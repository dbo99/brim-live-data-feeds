"""Actual supervised failures, validation and fixed public diagnostic inventory."""
import contextlib, hashlib, importlib.util, io, json, os, pathlib, subprocess, sys, tempfile, unittest
from unittest import mock
ROOT=pathlib.Path(__file__).resolve().parents[2]
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
runner=load('runner','scripts/run_scan_operational.py')
fixture=load('fixture','tests/test_phase2_product_publishers.py')
SENTINEL='SYNTHETIC_PRIVATE_FAILURE_SENTINEL'

class ProvisioningFailureTests(unittest.TestCase):
    provisioner = load('provisioner', 'tests/soil_moisture/run_sms_hosted_qualification.py')

    def test_workflow_provision_failure_reaches_log_without_private_stderr(self):
        workflow = json.loads(subprocess.check_output([
            'ruby', '-ryaml', '-rjson', '-e', 'puts JSON.generate(YAML.load_file(ARGV[0]))',
            str(ROOT/'.github/workflows/build-scan-soil-moisture-latest.yml')], text=True))
        step = next(s for s in workflow['jobs']['prepare-candidate']['steps']
                    if s['name'] == 'Provision the supported bounded SCAN runtime')
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            sudo = root/'sudo'
            sudo.write_text(f'#!/bin/sh\necho {SENTINEL} >&2\nexit 47\n')
            sudo.chmod(0o700)
            env = dict(os.environ, PATH=tmp + os.pathsep + os.environ['PATH'], RUNNER_TEMP=tmp)
            result = subprocess.run(['bash', '-c', step['run']], cwd=ROOT, env=env,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 1)
            self.assertIn('Provisioning CHILD_FAILURE stage=APT_PLAN '
                          'exception_class=CalledProcessError status=47', result.stdout)
            self.assertNotIn(SENTINEL, result.stdout + result.stderr)
            self.assertNotIn(tmp, result.stdout + result.stderr)
            self.assertIn(SENTINEL, (root/'scan-provision-bounded/child.stderr').read_text())
            self.assertFalse((root/'scan-control/runtime-lock.json').exists())

    def test_distinct_stage_refuses_before_any_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp)/'runtime'
            plan = f"'https://example.invalid/{SENTINEL}' test.deb 4 MD5Sum:{'0'*32}\n"
            with mock.patch.object(subprocess, 'check_output', return_value=plan), \
                 mock.patch.object(self.provisioner.urllib.request.OpenerDirector, 'open',
                                   side_effect=AssertionError('unexpected download')) as opener:
                with self.assertRaisesRegex(self.provisioner.AptRouteError, '^DIRECT_ORIGIN$'):
                    self.provisioner.provision(out)
                opener.assert_not_called()
            report = self.provisioner.provision_failure_path(out).read_text()
            self.assertEqual(json.loads(report),
                             {'stage':'APT_ROUTE', 'exception_class':'AptRouteError',
                              'status':None, 'predicate':'DIRECT_ORIGIN'})
            self.assertNotIn(SENTINEL, report)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.provisioner.report_provision_failure(self.provisioner.provision_failure_path(out), 'CHILD_FAILURE')
            self.assertIn('predicate=DIRECT_ORIGIN', output.getvalue())
            self.assertNotIn(SENTINEL, output.getvalue())

    def test_configured_canonical_pool_with_different_regional_priorities(self):
        resolve = self.provisioner.apt_download_url
        package = 'pool/main/p/pkg/pkg_1_amd64.deb'
        alias = 'mirror+file:/etc/apt/apt-mirrors.txt/' + package
        canonical = 'https://archive.ubuntu.com/ubuntu/'
        layouts = [
            canonical + ' priority:1\nhttp://azure.archive.ubuntu.com/ubuntu/ priority:2\n'
            'https://security.ubuntu.com/ubuntu/ priority:3',
            'http://us-east-1.ec2.archive.ubuntu.com/ubuntu/\tpriority:1\n'
            + canonical + '\tpriority:2\nhttps://security.ubuntu.com/ubuntu/\tpriority:3',
        ]
        for layout in layouts:
            with self.subTest(layout=layout):
                self.assertEqual(resolve(alias, layout), canonical + package)
        for direct in [canonical, 'http://azure.archive.ubuntu.com/ubuntu/', 'https://security.ubuntu.com/ubuntu/']:
            self.assertEqual(resolve(direct + package), direct + package)

    def test_refused_routes_do_not_supply_a_download_destination(self):
        resolve = self.provisioner.apt_download_url
        alias = 'mirror+file:/etc/apt/apt-mirrors.txt/pool/main/p.deb'
        for uri, layout, reason in [
            (alias, 'http://us-east-1.ec2.archive.ubuntu.com/ubuntu/ priority:1', 'CANONICAL_ENTRY'),
            (alias, '# https://archive.ubuntu.com/ubuntu/ priority:1', 'CANONICAL_ENTRY'),
            (alias, 'https://archive.ubuntu.com/ubuntu/other priority:1', 'CANONICAL_ENTRY'),
            (alias, 'x' * 65537, 'MIRROR_FILE'),
            (alias.replace('apt-mirrors.txt', 'other'), '', 'MIRROR_REFERENCE'),
            (alias.replace('pool/main', 'pool/%2e%2e'), '', 'POOL_PATH'),
            (alias + '?private=1', '', 'URL_COMPONENTS'),
            ('https://archive.ubuntu.com:8443/ubuntu/pool/p.deb', '', 'URL_COMPONENTS'),
            ('http://us-east-1.ec2.archive.ubuntu.com/ubuntu/pool/p.deb', '', 'DIRECT_ORIGIN'),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(self.provisioner.AptRouteError, '^' + reason + '$'):
                resolve(uri, layout)

    def test_bad_print_uris_fields_refuse_before_downloading(self):
        m = self.provisioner
        uri = "'https://archive.ubuntu.com/ubuntu/pool/main/p/pkg.deb'"
        digest = 'MD5Sum:' + '1'*32
        for fields, predicate in [
            ('pkg.deb', 'PLAN_FIELDS'), (f'../pkg.deb 7 {digest}', 'PACKAGE_NAME'),
            (f'pkg.deb invalid {digest}', 'PACKAGE_SIZE'), ("pkg.deb 7 ''", 'CATALOG_DIGEST'),
        ]:
            with self.subTest(predicate=predicate), tempfile.TemporaryDirectory() as tmp:
                out = pathlib.Path(tmp)/'runtime'
                with mock.patch.object(subprocess, 'check_output', return_value=f'{uri} {fields}\n'), \
                     mock.patch.object(m.urllib.request.OpenerDirector, 'open') as fetch:
                    with self.assertRaisesRegex(m.AptRouteError, '^' + predicate + '$'):
                        m.provision(out)
                    fetch.assert_not_called()
                self.assertEqual(json.loads(m.provision_failure_path(out).read_bytes())['predicate'], predicate)

    def test_plan_routes_to_canonical_and_verifies_catalog_before_install(self):
        m = self.provisioner
        uri = 'mirror+file:/etc/apt/apt-mirrors.txt/pool/main/p/pkg/pkg.deb'
        body = b'fixture'
        good = 'SHA256:' + hashlib.sha256(body).hexdigest()
        for size, digest, verified in [(len(body), good, True), (len(body), 'SHA256:' + '0'*64, False),
                                       (len(body)+1, good, False)]:
            with self.subTest(size=size, verified=verified), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                mirror = root/'mirrors'
                mirror.write_text('http://us-east-1.ec2.archive.ubuntu.com/ubuntu/ priority:1\n'
                                  'https://archive.ubuntu.com/ubuntu/ priority:2\n')
                plan = f"'{uri}' pkg.deb {size} {digest}\n"
                response = io.BytesIO(body)
                response.status = 200
                with mock.patch.object(m, 'APT_MIRROR_FILE', mirror), \
                     mock.patch.object(subprocess, 'check_output', return_value=plan), \
                     mock.patch.object(m.urllib.request.OpenerDirector, 'open', return_value=response) as fetch, \
                     mock.patch.object(m, 'command', side_effect=RuntimeError('fixture install boundary')) as install:
                    with self.assertRaises(RuntimeError if verified else AssertionError):
                        m.provision(root/'runtime')
                    self.assertEqual(fetch.call_count, 1)
                    self.assertEqual(fetch.call_args.args[0].full_url, 'https://archive.ubuntu.com/ubuntu/pool/main/p/pkg/pkg.deb')
                    if verified:
                        self.assertIn('--no-download', install.call_args.args[0])
                    else:
                        install.assert_not_called()

    def test_untrusted_route_predicate_is_not_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = pathlib.Path(tmp)/'refusal'
            report.write_text(json.dumps(dict(stage='APT_ROUTE', exception_class='AptRouteError',
                                              predicate=SENTINEL, status=None)))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.provisioner.report_provision_failure(report, 'CHILD_FAILURE')
            self.assertNotIn(SENTINEL, output.getvalue())

    def test_scratch_failure_preserves_original_exception_and_existing_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp)/'already-present'
            out.mkdir()
            report = self.provisioner.provision_failure_path(out)
            with self.assertRaises(FileExistsError):
                self.provisioner.provision(out)
            self.assertEqual(json.loads(report.read_bytes()), {
                'stage':'SCRATCH', 'exception_class':'FileExistsError', 'status':None})
            report.write_text(SENTINEL)
            with self.assertRaises(FileExistsError):
                self.provisioner.provision(out)
            self.assertEqual(report.read_text(), SENTINEL)

    def test_untrusted_or_missing_diagnostic_emits_only_fixed_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp)/'report'
            for data in (None, b'{' + SENTINEL.encode(), b'x'*513,
                         json.dumps({'stage':SENTINEL, 'exception_class':[SENTINEL],
                                     'status':True, 'stderr':SENTINEL}).encode()):
                if data is not None:
                    path.write_bytes(data)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.provisioner.report_provision_failure(path, 'SUPERVISOR_FAILURE')
                self.assertEqual(output.getvalue().strip(),
                                 'Provisioning SUPERVISOR_FAILURE stage=UNAVAILABLE '
                                 'exception_class=UNAVAILABLE status=unavailable')


def failed_records(source, predecessor, run_id, digest, cutoff, station):
    import scan_operational_guard as g
    versions = dict(soilDB='2.9.2', httr='1.4.9', curl='8.1.0')
    selected = {}
    for name, version in versions.items():
        archive = name + '_' + version + '.tar.gz'
        selected[name] = dict(version=version, archive=archive, sha256=g.CORE_ARCHIVES[name],
                              url='https://cran.r-project.org/src/contrib/' + archive)
    lock = dict(R='4.6.1', selected=selected, reused_platform_packages={})
    qualification = dict(status='PASS', platform='linux', source_sha=source, provider_requests=0,
                         external_egress_denied=True, runtime=dict(R=lock['R'], packages=versions))
    identity = dict(source_sha=source, run_id=str(run_id), run_attempt='1')
    end, release = g.standing_deadlines(g.date_value(cutoff) + g.DAY)
    approval = dict(identity, kind='standing', status='ADMITTED', provider_invoked_by_guard=False, budgets=g.BUDGETS,
                    source_cutoff_date=cutoff, policy_sha256=digest, predecessor_commit=predecessor,
                    not_after_utc=end.strftime('%Y-%m-%dT%H:%M:%SZ'),
                    release_not_after_utc=release.strftime('%Y-%m-%dT%H:%M:%SZ'))
    plan = g.request_plan(ROOT, cutoff)
    reservation = dict(state='UNKNOWN_RESERVED_BEFORE_LAUNCH', run_id=run_id, attempt=1, source_cutoff_date=cutoff,
                       request_plan=plan, maximum_requests=87, maximum_decoded_bytes=182452224)
    receipts = [dict(request_key=k, attempt=i, method='GET' if i == 1 else 'POST', state='COMPLETE',
                     status=(503 if i == 4 else 200) if station else 504, body_bytes=15,
                     body_allowance_reserved=g.BUDGETS['SCAN_HTTP_RESPONSE_BYTES'], timeout_seconds=20)
                for i, k in enumerate(plan if station else plan[:1], 1)]
    runtime = dict(identity, account_predicate=False, raw_provider_errors_disclosed=False,
                   account=dict(requests=len(receipts), body_bytes=15*len(receipts), fatal=None, receipts=receipts))
    if station:
        runtime.update(status='ACCOUNT_REJECTED', phase='ACCOUNT_PREDICATE', builder_state='RETURNED',
                       exception_class='NONE', account_refusal='RECEIPT_STATUS')
    else:
        runtime.update(status='BUILDER_EXCEPTION', phase='BUILDER', builder_state='EXCEPTION',
                       exception_class='SIMPLE_ERROR', account_refusal='REQUEST_COUNT_TYPE')
    return {'approval-initial': approval, 'approval-pre-acquisition': dict(approval, runtime_signature=g.runtime_signature(lock)),
            'runtime-lock': lock, 'hosted-qualification': qualification, 'campaign-reservation': reservation,
            'runtime-account': runtime}


def check_grid_finalizer(control, mode):
    """Use the native calendar fixture's unmodified R receipt with synthetic job evidence."""
    env = os.environ
    records = failed_records(env['GITHUB_SHA'], 'c'*40, int(env['GITHUB_RUN_ID']),
                             hashlib.sha256(env['SCAN_DAILY_PILOT_JSON'].encode()).hexdigest(),
                             env['SCAN_SOURCE_CUTOFF_DATE'], True)
    control = pathlib.Path(control)
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        dest = root/'scan-control'
        dest.mkdir()
        for key in ('campaign-reservation', 'runtime-account'):
            records[key] = json.loads((control/(key+'.json')).read_bytes())
        for key, value in records.items():
            (dest/(key+'.json')).write_text(json.dumps(value))
        ok = mode == 'recover'
        steps = ['acquisition','validation','metadata'] if ok else ['acquisition']
        for step in steps:
            path = root/f'scan-{step}-bounded'
            path.mkdir()
            (path/'bounded.json').write_text(json.dumps(dict(returncode=int(not ok), reason=None,
                                                           remaining_owned_processes=[])))
        rc = runner.finalize(root, *(['success']*3 if ok else ['failure','skipped','skipped']))
        summary = json.loads((dest/'failure-summary.json').read_bytes())
        if ok:
            assert rc == 0 and summary['outcome'] == 'VALIDATED_CANDIDATE'
        elif mode in ('twice','peer'):
            assert rc == 0 and summary['outcome'] == 'ACCOUNTED_STATION_HTTP_FAILURE'
        else:
            assert rc == 1 and summary['outcome'] == 'BUILDER_EXCEPTION'


def repeat_failure(records):
    records['campaign-reservation']['station_503_retry'] = 'after-grid-v1'
    runtime = records['runtime-account']
    runtime.update(status='BUILDER_EXCEPTION', phase='BUILDER', builder_state='EXCEPTION',
                   exception_class='SIMPLE_ERROR')
    account = runtime['account']
    rows = account['receipts']
    for row in rows:
        row['headers_verified'] = True
    rows.append(dict(rows[3], attempt=len(rows)+1))
    account.update(requests=len(rows), body_bytes=sum(r['body_bytes'] for r in rows))


class FailureTests(unittest.TestCase):
    def unknown_get_case(self):
        """Synthetic controls only. No repository, provider, or dispatch."""
        import zipfile
        self.enterContext(mock.patch.object(sys, "path", [str(ROOT/"scripts"), *sys.path]))
        import scan_operational_guard as g
        self.g = g
        f = load("scan_rows", "tests/soil_moisture/test_scan_operational.py").StandingTests()
        self.f = f
        f.root, f.states, f.workflow_state = ROOT, {}, "active"
        old, generation, new = "a"*40, "b"*40, "c"*40
        digest = "d"*64
        anchor = f.run_row(1, "2026-12-02", "schedule", old)
        row = self.row = f.run_row(2, "2026-12-03", "workflow_dispatch", old)
        row.update(conclusion="failure", actor=dict(id=7, login="fixture"), triggering_actor=dict(id=7, login="fixture"))
        jobs = f.make_jobs(row)
        jobs[2].update(steps=[], conclusion="skipped")
        jobs[0]["conclusion"] = "failure"
        for step, result in zip(jobs[0]["steps"][9:], ["failure", "skipped", "skipped", "failure", "skipped"]):
            step["conclusion"] = result
        f.jobs = {row["id"]: jobs}
        f.current = f.run_row(3, "2026-12-04", "schedule", new, active=True)
        f.history = [anchor, row, f.current]
        records = self.records = failed_records(old, generation, row["id"], digest, "2026-12-02", False)
        records["campaign-reservation"]["station_503_retry"] = g.STATION_503
        runtime = records["runtime-account"]
        runtime.update(exception_class="SCAN_FATAL", account_refusal="FATAL_PRESENT")
        runtime["account"].update(body_bytes=0, fatal="PRESENT")
        runtime["account"]["receipts"][0].update(status=None, state="UNKNOWN", body_bytes=0)
        records["failure-summary"] = dict(schema="scan-safe-failure-1", outcome="BUILDER_EXCEPTION",
            runtime_status="BUILDER_EXCEPTION", phase="BUILDER", exception_class="SCAN_FATAL",
            account_refusal="FATAL_PRESENT", acquisition_supervision="CHILD_FAILURE", raw_logs_public=False,
            build_step="failure", validation_step="skipped", metadata_step="skipped")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            for key, value in records.items():
                archive.writestr(key+".json", json.dumps(value))
        data = buf.getvalue()
        h = hashlib.sha256(data).hexdigest()
        f.control = dict(id=123, name=f"scan-control-{row['id']}-1", expired=False,
                         size_in_bytes=len(data), digest="sha256:"+h,
                         workflow_run=dict(id=row["id"], head_sha=old, head_branch="main",
                                           repository_id=g.REPOSITORY_ID, head_repository_id=g.REPOSITORY_ID))
        self.binding = dict(run_id=row["id"], job_id=jobs[0]["id"], artifact_id=123, artifact_sha256=h)
        previous = dict(reviewed_source=old, policy_sha256=digest, station_503_retry=g.STATION_503)
        self.term = dict(previous, through=2, accept_unknown_get_v1=self.binding)
        f.policy = dict(approved=True, schema=g.STANDING, kind="standing", code_sha256=g.code_pins(ROOT),
                        budgets=g.BUDGETS, acquire_only=False, first_day="2026-12-02", reviewed_source=new,
                        predecessor_commit=generation, predecessor_source=old, predecessor_run_id=anchor["id"],
                        prior_standing=dict(previous, generation=generation), prior_executions_v1=[self.term])
        for name, action in dict(github=f.api, live_main=lambda root:new, ancestor=lambda *_:None,
                                 closure_matches=lambda root,a,b:a==b,
                                 generation_anchor=lambda *_:(generation,anchor,g.date_value("2026-12-01"))).items():
            self.enterContext(mock.patch.object(g, name, side_effect=action))
        self.download = self.enterContext(mock.patch.object(subprocess, "check_output", return_value=data))

    def replay_unknown_get(self, **env):
        f = self.f
        self.term["event_sha256"] = self.g.execution_seal(f.policy["predecessor_commit"], self.term, [self.row])
        f.raw = json.dumps(f.policy)
        f.digest = hashlib.sha256(f.raw.encode()).hexdigest()
        return self.g.admit(f.policy, dict(f.standing_env(), **env),
                            self.g.stamp(f.current["created_at"]), f.policy["code_sha256"],
                            f.current, f.history, root=ROOT)

    def test_opt_in_is_historical_only(self):
        self.unknown_get_case()
        g = self.g
        with mock.patch.dict(self.term):
            self.term.pop("accept_unknown_get_v1")
            with self.assertRaisesRegex(g.Refused, "UNKNOWN_FAILED_RECEIPT"):
                self.replay_unknown_get()
        for _ in range(2):
            self.assertEqual(self.replay_unknown_get()["source_cutoff_date"], "2026-12-03")
        with mock.patch.dict(self.f.current, created_at="2026-12-03T22:00:00Z"), self.assertRaisesRegex(g.Refused, "DAY_SPENT"):
            self.replay_unknown_get()
        for env in (dict(SCAN_PROVIDER_HOLD="true"), dict(SCAN_PROVIDER_HOLD=""),
                    dict(SCAN_NRCS_CLEARANCE=""), dict(GITHUB_RUN_ATTEMPT="2")):
            with self.assertRaises(g.Refused):
                self.replay_unknown_get(**env)
        self.f.workflow_state = "disabled_manually"
        with self.assertRaisesRegex(g.Refused, "AUTHORITY_REVOKED"):
            self.replay_unknown_get()

    def test_only_exact_archive_and_failed_graph(self):
        self.unknown_get_case()
        preparation = self.f.jobs[self.row["id"]][0]
        for obj, change in ((self.binding, dict(run_id=1)), (self.binding, dict(job_id=1)),
                            (self.binding, dict(artifact_id=1)), (self.binding, dict(artifact_sha256="0"*64)),
                            (self.binding, dict(job_id=True)), (self.f.control, dict(expired=True)),
                            (self.row, dict(head_sha="e"*40)), (self.row, dict(run_attempt=2)),
                            (preparation["steps"][12], dict(conclusion="success")),
                            (preparation["steps"][10], dict(conclusion="success")),
                            (self.f.jobs[self.row["id"]][2], dict(conclusion="failure"))):
            with self.subTest(change=change), mock.patch.dict(obj, change), self.assertRaises(self.g.Refused):
                self.replay_unknown_get()
        self.download.return_value += b"changed"
        with self.assertRaisesRegex(self.g.Refused, "CHANGED_REFUSAL_ARCHIVE"):
            self.replay_unknown_get()

    def test_no_known_stop_or_inferred_measurement(self):
        self.unknown_get_case()
        runtime = self.records["runtime-account"]
        account = runtime["account"]
        receipt = account["receipts"][0]
        for obj, change in ((runtime, dict(fatal_reason="PROVIDER_STOP")), (runtime, dict(fatal_reason="UNKNOWN")),
                            (account, dict(requests=True)), (account, dict(fatal=None)), (receipt, dict(attempt=2)),
                            (receipt, dict(status=429)), (receipt, dict(headers_verified=True)),
                            (receipt, dict(body_bytes=1)), (receipt, dict(state="COMPLETE"))):
            with self.subTest(change=change), mock.patch.dict(obj, change), self.assertRaises(self.g.Refused):
                self.g.verify_unknown_get(runtime, self.row)
        with mock.patch.dict(runtime, fatal_reason="BACKEND_EXCEPTION"):
            self.g.verify_unknown_get(runtime, self.row)

    def test_unknown_get_sealed_initial_refusal(self):
        import zipfile
        self.unknown_get_case()
        g = self.g
        row = self.f.run_row(3, "2026-12-04", "schedule", self.row["head_sha"])
        row["conclusion"] = "failure"
        jobs = self.f.make_jobs(row)
        jobs[2].update(steps=[], conclusion="skipped")
        jobs[0]["conclusion"] = "failure"
        for step in jobs[0]["steps"][2:14]:
            step["conclusion"] = "skipped"
        for i in (2, 12):
            jobs[0]["steps"][i]["conclusion"] = "failure"
        self.f.jobs[row["id"]] = jobs
        initial = dict(status="UNKNOWN_FAILED_RECEIPT", provider_invoked_by_guard=False,
                       run_id=str(row["id"]), run_attempt="1", source_sha=row["head_sha"])
        summary = dict(schema="scan-safe-failure-1", outcome="NOT_RUN", phase="UNVERIFIED",
                       runtime_status="UNVERIFIED", exception_class="UNVERIFIED", account_refusal="UNVERIFIED",
                       acquisition_supervision="MISSING", build_step="skipped", validation_step="skipped",
                       metadata_step="skipped", raw_logs_public=False)
        day = g.operating_day(self.row)

        def replay(prior=day, extra=False):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as archive:
                archive.writestr("approval-initial.json", json.dumps(initial))
                archive.writestr("failure-summary.json", json.dumps(summary))
                if extra:
                    archive.writestr("campaign-reservation.json", "{}")
            with mock.patch.object(g, "control_archive", return_value=buf.getvalue()):
                return g.verify_standing_history(ROOT, row, self.f.policy["reviewed_source"], row["head_sha"],
                                                 self.f.policy["prior_standing"], bound_days={day}, unknown_day=prior)
        self.assertIsNone(replay())
        with self.assertRaises(g.Refused):
            replay(prior=None)
        with self.assertRaises(g.Refused):
            replay(extra=True)
        for obj, change in ((initial, dict(status="PROVIDER_HOLD_OR_UNKNOWN")),
                            (summary, dict(build_step="failure")), (jobs[0]["steps"][8], dict(conclusion="failure"))):
            with mock.patch.dict(obj, change), self.assertRaises(g.Refused):
                replay()

    def test_complete_standing_endpoint_and_station_failures(self):
        with mock.patch.object(sys, 'path', [str(ROOT/'scripts'), *sys.path]):
            for event in ('schedule', 'workflow_dispatch'):
                for cutoff in ('2026-12-04', '2027-01-01'):
                    for station in (False, True):
                        with self.subTest(event=event, cutoff=cutoff, station=station):
                            self.check_standing_failure(event, cutoff, station)

    def test_full_grid_failed_repeat_remains_spent(self):
        with mock.patch.object(sys, 'path', [str(ROOT/'scripts'), *sys.path]):
            for cutoff in ('2026-12-04','2027-01-01'):
                self.check_standing_failure('workflow_dispatch', cutoff, True, repeat=True)

    def check_standing_failure(self, event, cutoff, station, repeat=False):
        raw = '{"kind":"standing"}'
        records = failed_records('a'*40, 'c'*40, 123, hashlib.sha256(raw.encode()).hexdigest(), cutoff, station)
        if event == 'schedule':
            raw = json.dumps(dict(kind='standing', runtime_signature=records['approval-pre-acquisition']['runtime_signature']))
            for key in ('approval-initial', 'approval-pre-acquisition'):
                records[key]['policy_sha256'] = hashlib.sha256(raw.encode()).hexdigest()
        if repeat:
            raw = json.dumps(dict(kind='standing', approved=True, schema='scan-standing-3',
                                  acquire_only=False, station_503_retry='after-grid-v1'))
            for key in ('approval-initial','approval-pre-acquisition'):
                records[key]['policy_sha256'] = hashlib.sha256(raw.encode()).hexdigest()
            repeat_failure(records)
        reservation, runtime = records['campaign-reservation'], records['runtime-account']
        account = runtime['account']
        item = account['receipts'][3 if station else 0]
        env = dict(GITHUB_EVENT_NAME=event, GITHUB_SHA='a'*40, GITHUB_RUN_ID='123',
                   GITHUB_RUN_ATTEMPT='1', SCAN_SOURCE_CUTOFF_DATE=cutoff, SCAN_DAILY_PILOT_JSON=raw)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, env):
            root = pathlib.Path(tmp)
            control = root/'scan-control'
            control.mkdir()
            for name, value in records.items():
                (control/(name+'.json')).write_text(json.dumps(value))
            bounded = root/'scan-acquisition-bounded'
            bounded.mkdir()
            (bounded/'bounded.json').write_text(json.dumps(dict(returncode=1, reason=None, remaining_owned_processes=[])))
            self.assertEqual(runner.finalize(root, 'failure', 'skipped', 'skipped'), 0)
            report = json.loads((control/'failure-summary.json').read_text())
            self.assertEqual(report['outcome'], 'ACCOUNTED_STATION_HTTP_FAILURE' if station else 'ACCOUNTED_ENDPOINT_504')
            self.assertEqual(report['build_step'], 'failure')
            for record, update in [(runtime, {'source_sha':'b'*40}), (account, {'fatal':'scan_provider_refusal'}),
                                   (account, {'receipts':[]}), (account, {'requests':2}), (item, {'method':'GET' if station else 'POST'}),
                                   (item, {'attempt':True}), (item, {'request_key':'other'}), (item, {'status':200}),
                                   (item, {'body_allowance_reserved':0}), (item, {'timeout_seconds':False}),
                                   (item, {'state':'STARTED'}), (item, {'status':429}), (item, {'timeout_seconds':21}),
                                   (item, {'body_bytes':16}), (account, {'body_bytes':2097153})]:
                with self.subTest(update=update), mock.patch.dict(record, update):
                    self.assertIsNone(runner.accounted_failure(root, runtime))
            if repeat:
                last = account['receipts'][-1]
                for change in (dict(attempt=4), dict(request_key=account['receipts'][2]['request_key']),
                               dict(headers_verified=False), dict(status=200), dict(state='UNKNOWN'),
                               dict(status=429), dict(method='GET'), dict(body_allowance_reserved=0)):
                    with mock.patch.dict(last, change):
                        self.assertIsNone(runner.accounted_failure(root, runtime))
                with mock.patch.dict(os.environ, SCAN_DAILY_PILOT_JSON='{"kind":"standing"}'):
                    self.assertIsNone(runner.accounted_failure(root, runtime))
                # Reopening an already started supervisor cannot relaunch its child.
                with self.assertRaises(FileExistsError):
                    self.child(root,'scan-acquisition-bounded','raise AssertionError()')
            for update in ({'returncode':-9}, {'returncode':2}, {'reason':'TIME_LIMIT'}, {'remaining_owned_processes':[1]}):
                state = dict(returncode=1, reason=None, remaining_owned_processes=[])
                (bounded/'bounded.json').write_text(json.dumps(dict(state, **update)))
                self.assertIsNone(runner.accounted_failure(root, runtime))
            (bounded/'bounded.json').write_text(json.dumps(state))
            (control/'campaign-reservation.json').write_text(json.dumps(dict(reservation, run_id=321)))
            self.assertIsNone(runner.accounted_failure(root, runtime))

    def child(self,root,name,code,**limits):
        return runner.bounded([sys.executable,'-c',code],root/name,[root],limits.pop('seconds',5),**limits)
    def receipt(self,root,status='BUILT_ACCOUNT_COMPLETE',**values):
        control=root/'scan-control';control.mkdir(exist_ok=True)
        (control/'runtime-account.json').write_text(json.dumps(dict(dict(status=status,phase='COMPLETE',exception_class='NONE',account_refusal='NONE',account_predicate=True),**values)))
    def final(self,root,build='success',validation='success',metadata='success'):
        p=subprocess.run([sys.executable,'-B',str(ROOT/'scripts/run_scan_operational.py'),'finalize',str(root),build,validation,metadata],capture_output=True,timeout=5)
        body=(root/'scan-control/failure-summary.json').read_bytes()
        self.assertNotIn(SENTINEL.encode(),body+p.stdout+p.stderr)
        self.assertEqual(p.stderr,b'')
        result=json.loads(body);self.assertEqual(set(result),{'schema','outcome','runtime_status','phase','exception_class','account_refusal','build_step','validation_step','metadata_step','acquisition_supervision','raw_logs_public'})
        self.assertEqual(p.returncode,0 if result['outcome']=='VALIDATED_CANDIDATE' else 1)
        return result
    def test_actual_builder_and_account_failure_and_missing_receipt(self):
        for status in ['BUILDER_EXCEPTION','ACCOUNT_REJECTED','RUNTIME_RECEIPT_FAILURE',None]:
            with self.subTest(status=status),tempfile.TemporaryDirectory() as t:
                root=pathlib.Path(t);self.child(root,'scan-acquisition-bounded',f'print({SENTINEL!r});raise SystemExit(1)')
                if status:self.receipt(root,status,private=SENTINEL)
                self.assertEqual(self.final(root,'failure','skipped','skipped')['outcome'],status or 'RUNTIME_RECEIPT_FAILURE')
    def test_actual_supervisor_limits_and_launch_failure(self):
        cases=[('time','import time;time.sleep(5)',{'seconds':.1}),
               ('footprint','import time;time.sleep(5)',{'trigger':1}),
               ('file','import os;os.write(1,b"x"*8192);os.write(1,b"x")',{'file_limit':1024})]
        for name,code,limits in cases:
            with self.subTest(name=name),tempfile.TemporaryDirectory() as t:
                root=pathlib.Path(t);rc=self.child(root,'scan-acquisition-bounded',code,**limits);self.assertNotEqual(rc,0)
                self.assertEqual(json.loads((root/'scan-acquisition-bounded/bounded.json').read_text())['remaining_owned_processes'],[])
                if name=='file':self.assertLessEqual((root/'scan-acquisition-bounded/child.stdout').stat().st_size,1024)
                result=self.final(root,'failure','skipped','skipped')
                self.assertIn(result['outcome'],{'SUPERVISOR_FAILURE','RUNTIME_RECEIPT_FAILURE'})
        with tempfile.TemporaryDirectory() as t:
            root=pathlib.Path(t)
            with self.assertRaises(OSError):runner.bounded([str(root/'absent')],root/'scan-acquisition-bounded',[root],5)
            self.assertEqual(self.final(root,'failure','skipped','skipped')['outcome'],'SUPERVISOR_FAILURE')
    def test_cli_launch_failure_does_not_print_private_path(self):
        with tempfile.TemporaryDirectory() as t:
            root=pathlib.Path(t)
            p=subprocess.run([sys.executable,str(ROOT/'scripts/run_scan_operational.py'),'--output',str(root/'bounded'),'--root',str(root),'--seconds','5','--',str(root/SENTINEL)],capture_output=True,timeout=10)
            self.assertNotEqual(p.returncode,0)
            self.assertEqual(p.stderr,b'')
            self.assertNotIn(SENTINEL.encode(),p.stdout)
            self.assertNotIn(str(root).encode(),p.stdout)
    def test_actual_validator_positive_empty_quality_and_last_good(self):
        for defect in ['none','empty','quality']:
            with self.subTest(defect=defect),tempfile.TemporaryDirectory() as t:
                root=pathlib.Path(t);candidate=root/'candidate';last=root/'last-good'
                fixture.write_scan_product(candidate,'2026-11-11T00:00:00Z',station_name='SYNTHETIC')
                fixture.write_scan_product(last,'2026-11-10T00:00:00Z',station_name='SYNTHETIC')
                before={str(p.relative_to(last)):p.read_bytes() for p in last.rglob('*') if p.is_file()}
                summary=candidate/'docs/data/scan_soil_moisture_latest_summary.json'
                if defect!='none':
                    value=json.loads(summary.read_text());value['stations_with_any_current_wy_sms']=0 if defect=='empty' else SENTINEL;summary.write_text(json.dumps(value))
                self.receipt(root);self.child(root,'scan-acquisition-bounded','pass')
                rc=runner.bounded([sys.executable,str(ROOT/'scripts/scan_soil_moisture_publisher.py'),'validate','--root',str(candidate)],root/'scan-validation-bounded',[root],5)
                self.assertEqual(rc==0,defect=='none')
                if rc==0:self.child(root,'scan-metadata-bounded','pass')
                result=self.final(root,validation='success' if rc==0 else 'failure',metadata='success' if rc==0 else 'skipped')
                self.assertEqual(result['outcome'],'VALIDATED_CANDIDATE' if rc==0 else 'VALIDATION_FAILURE')
                self.assertEqual(before,{str(p.relative_to(last)):p.read_bytes() for p in last.rglob('*') if p.is_file()})
    def test_unreviewed_values_never_pass_through(self):
        with tempfile.TemporaryDirectory() as t:
            root=pathlib.Path(t);self.receipt(root,SENTINEL)
            p=root/'scan-control/runtime-account.json';value=json.loads(p.read_text());value.update(phase=SENTINEL,exception_class=[SENTINEL]);p.write_text(json.dumps(value))
            self.child(root,'scan-acquisition-bounded','raise SystemExit(1)')
            self.assertEqual(self.final(root,'failure','skipped','skipped')['outcome'],'RUNTIME_RECEIPT_FAILURE')
    def test_refusal_missing_unknown_or_conflicting_never_passes(self):
        for code in [None,SENTINEL,['NONE'],'TIMEOUT_LIMIT']:
            with self.subTest(code=code),tempfile.TemporaryDirectory() as t:
                root=pathlib.Path(t);self.receipt(root,account_refusal=code)
                self.child(root,'scan-acquisition-bounded','pass')
                result=self.final(root)
                self.assertEqual(result['outcome'],'RUNTIME_RECEIPT_FAILURE')
                self.assertEqual(result['account_refusal'],'TIMEOUT_LIMIT' if code=='TIMEOUT_LIMIT' else 'UNVERIFIED')
    def test_actual_R_serialized_refusals_reach_independent_finalizer(self):
        directory=os.environ.get('SCAN_R_RECEIPT_TEST_DIR')
        if not directory:self.skipTest('Run after the confined R receipt suite for cross-process evidence')
        paths=list(pathlib.Path(directory).glob('clause-*.json'))
        self.assertEqual(len(paths),15)
        reasons = list(pathlib.Path(directory).glob("meter-*.json"))
        self.assertEqual(len(reasons), 7)
        paths += reasons
        paths += [pathlib.Path(directory)/(n+'.json') for n in ['snapshot','predicate-exception','corrected-meter']]
        for path in paths:
            with self.subTest(name=path.name),tempfile.TemporaryDirectory() as t:
                root=pathlib.Path(t);control=root/'scan-control';control.mkdir()
                body=path.read_bytes();(control/'runtime-account.json').write_bytes(body);runtime=json.loads(body)
                good=runtime['status']=='BUILT_ACCOUNT_COMPLETE'
                self.child(root,'scan-acquisition-bounded','pass' if good else 'raise SystemExit(1)')
                if good:
                    self.child(root,'scan-validation-bounded','pass');self.child(root,'scan-metadata-bounded','pass')
                result=self.final(root,'success' if good else 'failure','success' if good else 'skipped','success' if good else 'skipped')
                self.assertEqual(result['account_refusal'],runtime['account_refusal'])
                self.assertEqual(result['outcome'],'VALIDATED_CANDIDATE' if good else runtime['status'])
    def test_metadata_failure_cannot_publish(self):
        with tempfile.TemporaryDirectory() as t:
            root=pathlib.Path(t);self.receipt(root)
            self.child(root,'scan-acquisition-bounded','pass');self.child(root,'scan-validation-bounded','pass')
            self.child(root,'scan-metadata-bounded','raise SystemExit(1)')
            self.assertEqual(self.final(root,metadata='failure')['outcome'],'RUNTIME_RECEIPT_FAILURE')
    def test_absent_supervisor_cannot_be_success(self):
        with tempfile.TemporaryDirectory() as t:
            root=pathlib.Path(t);self.receipt(root)
            self.assertEqual(self.final(root)['outcome'],'SUPERVISOR_FAILURE')
    def test_actual_workflow_validation_metadata_and_finalization(self):
        workflow=json.loads(subprocess.check_output(['ruby','-ryaml','-rjson','-e','puts JSON.generate(YAML.load_file(ARGV[0]))',str(ROOT/'.github/workflows/build-scan-soil-moisture-latest.yml')],text=True))
        steps=workflow['jobs']['prepare-candidate']['steps']
        bodies=[next(s['run'] for s in steps if s.get('id')==ident) for ident in ['validation','candidate_metadata']]
        bodies.append(next(s['run'] for s in steps if s['name']=='Record fixed-label SCAN outcome'))
        with tempfile.TemporaryDirectory() as t:
            root=pathlib.Path(t);candidate=root/'scan-soil-moisture-candidate/candidate'
            fixture.write_scan_product(candidate,'2026-11-11T00:00:00Z',station_name='SYNTHETIC')
            control = root/'scan-control'
            control.mkdir()
            fixtures = load('scan_plan_fixture','tests/soil_moisture/test_scan_operational.py')
            fixtures.write_account_fixture(control, '2026-11-10')
            self.child(root,'scan-acquisition-bounded','pass')
            env=dict(os.environ,RUNNER_TEMP=str(root),GITHUB_SHA='a'*40,SCAN_SOURCE_CUTOFF_DATE='2026-11-10',SCAN_BUILD_OUTCOME='success',SCAN_VALIDATION_OUTCOME='success',SCAN_METADATA_OUTCOME='success')
            for body in bodies:
                p=subprocess.run(['bash','--noprofile','--norc','-e','-c',body],cwd=ROOT,env=env,capture_output=True,timeout=15)
                self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertNotIn(SENTINEL.encode(),p.stdout+p.stderr)
            metadata=json.loads((root/'scan-soil-moisture-candidate/candidate-metadata.json').read_text())
            self.assertEqual([x['path'] for x in metadata['files']],['docs/data/'+n for n in runner.PRODUCTS])
            self.assertEqual(json.loads((root/'scan-control/failure-summary.json').read_text())['outcome'],'VALIDATED_CANDIDATE')

if __name__=='__main__':unittest.main()
