"""Finite C13R decision, actual workflow integration, and disclosure tests."""
import copy,datetime as dt,importlib.util,json,pathlib,subprocess,tempfile,unittest,sys,hashlib,shlex,os
from unittest.mock import patch
ROOT=pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
def module(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
g=module('guard','scripts/scan_operational_guard.py');runner=module('runner','scripts/run_scan_operational.py')

def write_account_fixture(control, cutoff):
    plan = g.request_plan(ROOT, cutoff)
    receipts = [
        dict(attempt=i, method="GET" if i == 1 else "POST", request_key=key,
             state="COMPLETE", status=200, body_bytes=1, timeout_seconds=20)
        for i, key in enumerate(plan, 1)
    ]
    reservation = dict(state="UNKNOWN_RESERVED_BEFORE_LAUNCH", request_plan=plan, source_cutoff_date=cutoff)
    (control / "campaign-reservation.json").write_text(json.dumps(reservation))
    value = dict(status="BUILT_ACCOUNT_COMPLETE", account_refusal="NONE", account_predicate=True,
                 account=dict(requests=len(plan), fatal=None, body_bytes=len(plan), receipts=receipts),
                 raw_provider_errors_disclosed=False)
    (control / "runtime-account.json").write_text(json.dumps(value))
    return value


class FiniteTests(unittest.TestCase):
    def test_exact_history_endpoint_including_literal_date_range(self):
        self.assertFalse(g.valid_history_endpoint('actions/workflows/287560809/runs?created=2026-11-11..2026-11-20&per_page=100'))
        self.assertTrue(g.valid_history_endpoint('actions/runs/1234'))
        for bad in ('actions/runs/1234/attempts/2','actions/../secrets','actions/runs/0','https://example.invalid','actions/workflows/1/runs?per_page=100'):
            self.assertFalse(g.valid_history_endpoint(bad))
    def fixture(self,scheduled=False,day=13):
        now=g.stamp(f'2026-11-{day if scheduled else 11:02d}T14:35:00Z')
        sha='a'*40;pins={n:'b'*64 for n in g.CODE_PATHS}
        env=dict(GITHUB_ACTIONS='true',GITHUB_REPOSITORY=g.REPOSITORY,GITHUB_REF='refs/heads/main',GITHUB_REF_TYPE='branch',GITHUB_RUN_ATTEMPT='1',GITHUB_WORKFLOW_REF=g.REPOSITORY+'/'+g.WORKFLOW+'@refs/heads/main',GITHUB_RUN_ID='900',GITHUB_RUN_NUMBER='147',GITHUB_SHA=sha,GITHUB_EVENT_NAME='schedule' if scheduled else 'workflow_dispatch',SCAN_PROVIDER_HOLD='false',SCAN_ACQUIRE_ONLY='false',SCAN_SOURCE_CUTOFF_DATE='2026-11-10')
        current=dict(id=900,run_number=147,run_attempt=1,workflow_id=g.WORKFLOW_ID,repository={'id':g.REPOSITORY_ID},head_sha=sha,head_branch='main',event=env['GITHUB_EVENT_NAME'],created_at=now.strftime('%Y-%m-%dT%H:%M:%SZ'),status='in_progress',conclusion=None)
        policy=dict(approved=True,schema='scan-c13r-finite-1',kind='pilot' if scheduled else 'manual',code_sha256=pins,budgets=dict(g.BUDGETS),acquire_only=False)
        history=[current]
        if scheduled:
            policy.update(dates=[d.isoformat() for d in g.PILOT_DATES],expires_utc='2026-11-20T08:00:00Z',manual_run_id=800,manual_source_sha='c'*40,runtime_signature='d'*64)
            history.append(dict(current,id=800,event='workflow_dispatch',status='completed',conclusion='success',created_at='2026-11-11T17:00:00Z',head_sha='c'*40))
            for prev in range(13,day):history.append(dict(current,id=700+prev,created_at=f'2026-11-{prev:02d}T14:30:00Z',status='completed',conclusion='success'))
        else:policy.update(source_sha=sha,run_number=147,not_before_utc='2026-11-11T14:30:00Z',not_after_utc='2026-11-11T18:00:00Z',release_not_after_utc='2026-11-11T18:30:00Z',source_cutoff_date='2026-11-10')
        return [policy,env,now,pins,current,history]

    def test_retired_pilot_cannot_authorize_either_trigger(self):
        for args in [self.fixture(), *(self.fixture(True, d) for d in range(13,20))]:
            with self.assertRaisesRegex(g.Refused, 'NO_FINITE_POLICY'):
                g.admit(*args)

    def test_fail_closed_boundaries(self):
        for scheduled in (False, True):
            for field, updates in [
                    ('policy', {'approved':False}), ('policy', {'budgets':{}}),
                    ('policy', {'acquire_only':'false'}), ('policy', {'extra':'unreviewed'}),
                    ('env', {'GITHUB_RUN_ATTEMPT':'2'}), ('env', {'GITHUB_REF':'refs/heads/other'}),
                    ('env', {'GITHUB_ACTIONS':'false'}), ('env', {'GITHUB_WORKFLOW_REF':'wrong'}),
                    ('env', {'SCAN_PROVIDER_HOLD':''}), ('current', {'head_sha':'f'*40}),
                    ('current', {'repository':{'id':0}})]:
                case=RenewableTests().case(scheduled)
                case[field].update(updates)
                with self.subTest(field=field, updates=updates), self.assertRaises(g.Refused):
                    g.admit(**case)

    def test_actual_code_pins_ignore_only_data_changes(self):
        expected=g.code_pins(ROOT)
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp).resolve()
            for name in g.CODE_PATHS:(root/name).parent.mkdir(parents=True,exist_ok=True);(root/name).write_bytes((ROOT/name).read_bytes())
            self.assertEqual(g.code_pins(root),expected)
            (root/'docs/data').mkdir(parents=True)
            def git(*args):
                return subprocess.check_output(['git','-c','user.name=Synthetic','-c','user.email=fixture@example.invalid','-C',str(root),*args],stderr=subprocess.DEVNULL,text=True).strip()
            git('init','-q');git('add','--','.');git('commit','-qm','Synthetic code baseline')
            for value in ('first data-only commit','second data-only commit'):
                (root/'docs/data/current.json').write_text(value);self.assertEqual(g.code_pins(root),expected)
                git('add','--','docs/data/current.json');git('commit','-qm',value)
                case=RenewableTests().case(True)
                case['env']['GITHUB_SHA']=case['current']['head_sha']=git('rev-parse','HEAD')
                case['policy']['code_sha256']=expected
                case['pins']=g.code_pins(root)
                self.assertEqual(g.admit(**case)['status'],'ADMITTED')
            (root/'scripts/run_scan_operational.R').write_text('changed')
            changed=g.code_pins(root);self.assertNotEqual(changed,expected)
            case['pins']=changed
            with self.assertRaisesRegex(g.Refused,'CODE_CHANGED'):g.admit(**case)
            (root/'scripts/run_scan_operational.R').unlink()
            (root/'scripts/run_scan_operational.R').symlink_to(ROOT/'scripts/run_scan_operational.R')
            with self.assertRaises(g.Refused):g.code_pins(root)

    def test_public_artifact_exact_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp)/'artifact';(root/'candidate/docs/data').mkdir(parents=True)
            for name in runner.PRODUCTS:(root/'candidate/docs/data'/name).write_text('{}')
            (root/'candidate-metadata.json').write_text('{}');account=pathlib.Path(tmp)/'runtime-account.json'
            for cutoff in ("2026-12-31", "2027-01-01"):
                value = write_account_fixture(account.parent, cutoff)
                with patch.dict(os.environ, SCAN_SOURCE_CUTOFF_DATE=cutoff):
                    runner.audit_candidate(root,account)
                    for change in ("missing", "duplicate", "extra", "unknown", "failure", "bytes"):
                        damaged = copy.deepcopy(value)
                        receipts = damaged["account"]["receipts"]
                        if change == "missing": receipts.pop()
                        if change == "extra": receipts.append(receipts[-1])
                        if change == "duplicate": receipts[-1]["request_key"] = receipts[-2]["request_key"]
                        if change == "unknown": receipts[-1]["state"] = "UNKNOWN"
                        if change == "failure": receipts[-1]["status"] = 503
                        if change == "bytes": damaged["account"]["body_bytes"] += 1
                        account.write_text(json.dumps(damaged))
                        with self.subTest(cutoff=cutoff, change=change), self.assertRaises(AssertionError):
                            runner.audit_candidate(root,account)
            account.write_text(json.dumps(value))
            for name in ('raw-provider-error.txt','private-c9-receipt.json','config.json'):
                bad=root/name;bad.write_text('SYNTHETIC_PRIVATE_SENTINEL')
                with self.assertRaises(AssertionError):runner.audit_candidate(root,account)
                bad.unlink()

    def test_workflow_actual_order_and_guards(self):
        raw=(ROOT/g.WORKFLOW).read_text();w=json.loads(subprocess.check_output(['ruby','-ryaml','-rjson','-e','puts JSON.generate(YAML.load_file(ARGV[0]))',str(ROOT/g.WORKFLOW)],text=True))
        prepare=w['jobs']['prepare-candidate'];pub=w['jobs']['publish-to-main'];steps=prepare['steps'];bodies=[x.get('run','') for x in steps]
        initial=next(i for i,b in enumerate(bodies) if 'guard.py initial' in b);qual=next(i for i,b in enumerate(bodies) if 'qualification.sh' in b);pre=next(i for i,b in enumerate(bodies) if 'guard.py pre-acquisition' in b);build=next(i for i,b in enumerate(bodies) if 'run_scan_operational.R' in b)
        self.assertLess(initial,qual);self.assertLess(qual,pre);self.assertLess(pre,build)
        self.assertEqual(prepare['permissions'],{'contents':'read','actions':'read'})
        self.assertEqual(pub['permissions'],{'contents':'write','actions':'read'})
        self.assertEqual(pub['concurrency'],{'group':'brim-live-main-publish','cancel-in-progress':False,'queue':'max'})
        self.assertNotIn('concurrency',w)
        self.assertEqual(pub['timeout-minutes'] * 60, g.PUBLISH_JOB.total_seconds())
        checkout = pub['steps'][0]
        self.assertEqual(checkout['timeout-minutes'], steps[0]['timeout-minutes'])
        self.assertEqual(checkout['with'], {'ref': '${{ github.sha }}', 'fetch-depth': 0})
        self.assertLess(dt.timedelta(minutes=checkout['timeout-minutes']) + g.PUBLISH_RESERVE, g.PUBLISH_JOB)
        publish = pub['steps'][2]['run']
        self.assertLess(publish.index('guard.py publication'), publish.index('require_publication_fit()'))
        self.assertLess(publish.index('require_publication_fit()'), publish.index('main_publisher.py publish'))
        self.assertEqual(prepare['concurrency']['group'],'nrcs-provider-preparation')
        self.assertIn('--seconds 1200',bodies[build]);self.assertIn('SCAN_FETCH_TIMEOUT_SEC',g.BUDGETS)
        import re
        expected=['docs/data/'+p for p in runner.PRODUCTS]
        for job in (prepare,pub):
            body='\n'.join(s.get('run','') for s in job['steps']);self.assertEqual(re.findall(r'--allowlist (\S+)',body),expected)
        uploads=[x for x in steps if x.get('uses','').startswith('actions/upload-artifact')]
        self.assertEqual(len(uploads),2)
        self.assertNotIn('*',uploads[1]['with']['path']);self.assertNotIn('bounded',uploads[1]['with']['path'])
        for x in steps:
            if 'GH_TOKEN' in x.get('env',{}):self.assertIn('scan_operational_guard.py',x['run'])

    def test_actual_publisher_cli_metadata_order(self):
        publisher=module('publisher','scripts/main_publisher.py')
        w=json.loads(subprocess.check_output(['ruby','-ryaml','-rjson','-e','puts JSON.generate(YAML.load_file(ARGV[0]))',str(ROOT/g.WORKFLOW)],text=True))
        scripts={key:next(x['run'] for x in job['steps'] if 'scripts/main_publisher.py '+mode in x.get('run','')) for key,job,mode in [('prepare',w['jobs']['prepare-candidate'],'prepare'),('publish',w['jobs']['publish-to-main'],'publish')]}
        args={}
        for mode,body in scripts.items():
            cli=body.split('python3 scripts/main_publisher.py '+mode,1)[1].split('\n\n',1)[0]
            args[mode]=publisher.build_parser().parse_args([mode]+shlex.split(cli.replace('\\\n','')))
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp).resolve();candidate=root/'candidate';candidate.mkdir()
            for name in args['prepare'].allowlist:(candidate/name).parent.mkdir(parents=True,exist_ok=True);(candidate/name).write_text('SYNTHETIC')
            a=args['prepare'];a.candidate_root=str(candidate);a.output=str(root/'candidate-metadata.json');a.source_event_sha='a'*40;a.semantic_key='2026-11-11T00:00:00Z'
            publisher.prepare_metadata(a)
            values=dict(root=candidate,metadata_path=pathlib.Path(a.output),product_id=args['publish'].product_id,allowlist=args['publish'].allowlist,expected_source_sha='a'*40)
            publisher.validate_candidate_metadata(**values)
            with self.assertRaises(publisher.PublisherError):publisher.validate_candidate_metadata(**dict(values,expected_source_sha='b'*40))
            data=json.loads(pathlib.Path(a.output).read_text());data['files']=sorted(data['files'],key=lambda x:x['path']);pathlib.Path(a.output).write_text(json.dumps(data))
            with self.assertRaises(publisher.PublisherError):publisher.validate_candidate_metadata(**values)

    def test_bounded_child_failure_and_raw_log_nondisclosure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp).resolve();out=root/'bounded'
            self.assertEqual(runner.bounded([sys.executable,'-c','print("SYNTHETIC_PRIVATE_PROVIDER_ERROR");raise SystemExit(7)'],out,[root],5),7)
            self.assertIn('SYNTHETIC_PRIVATE_PROVIDER_ERROR',(out/'child.stdout').read_text())
            receipt=json.loads((out/'bounded.json').read_text());self.assertFalse(receipt['raw_logs_public']);self.assertEqual(receipt['remaining_owned_processes'],[])
            self.assertNotIn('SYNTHETIC_PRIVATE_PROVIDER_ERROR',json.dumps(receipt))

class RenewableTests(unittest.TestCase):
    def case(self, daily=False, ordinal=0, renew=False):
        # Straddle a calendar month with one slot arriving after UTC midnight.
        first = dt.date(2026,11,30)
        event = "schedule" if daily else "workflow_dispatch"
        manual_day = first - g.DAY
        day = first + ordinal*g.DAY if daily else manual_day
        clock = g.stamp(day.isoformat()+"T23:40:00Z")
        sha = "a"*40
        def row(n, kind, at, success=True):
            return dict(id=1000+n,run_number=n,run_attempt=1,workflow_id=g.WORKFLOW_ID,
                        repository={"id":g.REPOSITORY_ID},event=kind,head_branch="main",head_sha=sha,
                        created_at=at.isoformat().replace("+00:00","Z"),
                        status="completed" if success else "in_progress",conclusion="success" if success else None)
        def at(day):
            return g.stamp(day.isoformat()+"T23:35:00Z")
        manual = row(10,"workflow_dispatch",at(manual_day))
        anchor = row(11,"schedule",at(manual_day)) if renew else manual
        if renew:
            manual["created_at"] = "2026-11-10T22:30:00Z"
        if daily:
            prior = [row(anchor["run_number"]+i+1,"schedule",at(first+i*g.DAY)) for i in range(ordinal)]
            current = row(anchor["run_number"]+ordinal+1,event,at(day),False)
            history = [current,*prior,anchor]
        else:
            anchor = row(9,"schedule",at(manual_day-g.DAY))
            current = row(10,event,at(day),False)
            history = [current,anchor]
        env = FiniteTests().fixture()[1]
        env.update(GITHUB_EVENT_NAME=event,GITHUB_RUN_ID=str(current["id"]),
                   GITHUB_RUN_NUMBER=str(current["run_number"]),SCAN_SOURCE_CUTOFF_DATE=(day-g.DAY).isoformat())
        pins = {n:"b"*64 for n in g.CODE_PATHS}
        policy = dict(schema=g.RENEWABLE,approved=True,acquire_only=False,code_sha256=pins.copy(),
                      budgets=dict(g.BUDGETS),predecessor_run_id=anchor["id"])
        if daily:
            dates = [first+i*g.DAY for i in range(7)]
            policy.update(kind="daily",dates=[d.isoformat() for d in dates],window_minutes=840,
                          expires_utc=g.scheduled_window(dates[-1],840)[2].isoformat().replace("+00:00","Z"),
                          manual_run_id=manual["id"],manual_source_sha=sha,runtime_signature="d"*64)
        else:
            policy.update(kind="manual",source_sha=sha,run_number=current["run_number"],
                          not_before_utc="2026-11-29T23:20:00Z",not_after_utc="2026-11-30T02:20:00Z",
                          release_not_after_utc="2026-11-30T03:10:00Z",source_cutoff_date=(day-g.DAY).isoformat())
        return dict(policy=policy,env=env,now=clock,pins=pins,current=current,history=history,manual=manual,root=ROOT)

    def test_real_calendar_semantics_late_arrival_and_renewal(self):
        self.assertEqual(g.admit(**self.case())["source_cutoff_date"],"2026-11-28")
        for renew in (False,True):
            for slot in range(7):
                a = self.case(True,slot,renew)
                a["now"] += dt.timedelta(hours=2)
                a["current"]["created_at"] = (a["now"]-dt.timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
                r = g.admit(**a)
                self.assertEqual(r["source_cutoff_date"],(dt.date(2026,11,29)+slot*g.DAY).isoformat())
        a = self.case(True)
        a["current"]["head_sha"] = a["env"]["GITHUB_SHA"] = "f"*40
        self.assertEqual(g.admit(**a)["status"],"ADMITTED")  # same pinned closure, advancing data

    def test_calendar_year_and_water_year_limits_follow_actual_accounting(self):
        self.assertEqual(g.supported_cutoff(dt.date(2028,1,1)),dt.date(2027,12,31))
        self.assertEqual(g.supported_cutoff(dt.date(2027,10,2)),dt.date(2027,10,1))
        with self.assertRaisesRegex(g.Refused,"PRECEDES_CURRENT_WY"):
            g.supported_cutoff(dt.date(2027,10,1))
        for day, n, year in ((dt.date(2026,12,31), 29, 2026), (dt.date(2027,1,1), 29, 2026),
                             (dt.date(2027,1,2), 57, 2027), (dt.date(2028,2,29), 57, 2028)):
            cutoff = g.supported_cutoff(day)
            plan = g.request_plan(ROOT, cutoff.isoformat())
            self.assertEqual((cutoff, len(plan), len(set(plan))), (day-g.DAY, n, n))
            self.assertEqual(plan[:2], ["GET", f"2218/{year}"])
        a=self.case(True)
        a["policy"]["dates"]=["2027-01-01","2027-01-02"]
        end = dt.date(2027,1,2)
        a["policy"]["expires_utc"] = g.scheduled_window(end,840)[2].strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(g.calendar(a["policy"],"schedule")[0][-1], end)

    def test_renewable_refusals(self):
        for field,updates in (
            ("policy",{"approved":False}),("policy",{"schema":"unknown"}),("policy",{"acquire_only":True}),
            ("policy",{"budgets":{}}),("policy",{"code_sha256":{}}),("policy",{"source_sha":"f"*40}),
            ("policy",{"run_number":11}),("policy",{"source_cutoff_date":"2026-11-29"}),
            ("policy",{"release_not_after_utc":"2026-11-30T03:20:01Z"}),
            ("env",{"GITHUB_RUN_ATTEMPT":"2"}),("env",{"GITHUB_REF":"refs/heads/other"}),
            ("env",{"SCAN_PROVIDER_HOLD":"true"}),("current",{"status":"completed"}),
            ("current",{"head_branch":"other"}),("policy",{"predecessor_run_id":True})):
            with self.subTest(field=field,updates=updates):
                a=self.case();a[field].update(updates)
                with self.assertRaises(g.Refused):g.admit(**a)
        for updates in ({"dates":[]},{"dates":["2026-11-30"]*8},{"dates":["2026-11-30","2026-12-02"]},
                        {"window_minutes":841},{"expires_utc":"2027-02-01T00:00:00Z"},
                        {"manual_source_sha":"f"*40},{"runtime_signature":""}):
            with self.subTest(updates=updates):
                a=self.case(True);a["policy"].update(updates)
                with self.assertRaises(g.Refused):g.admit(**a)
        a=self.case(True);a["now"]=g.stamp("2026-12-09T00:00:00Z")
        with self.assertRaises(g.Refused):g.admit(**a)
        a=self.case(True,1);a["history"][1]["conclusion"]="failure"
        with self.assertRaisesRegex(g.Refused,"FAILED_OR_UNKNOWN"):g.admit(**a)
        for conclusion in ("cancelled","skipped",None):
            a=self.case(True,0,True);a["history"][-1]["conclusion"]=conclusion
            with self.assertRaises(g.Refused):g.admit(**a)
        a=self.case(True,1);a["history"].pop(1)
        with self.assertRaisesRegex(g.Refused,"INCOMPLETE_SUCCESSION"):g.admit(**a)
        a=self.case(True,1);a["history"][1]["created_at"]=a["current"]["created_at"]
        with self.assertRaisesRegex(g.Refused,"DUPLICATE"):g.admit(**a)
        a=self.case(True,0,True);a["history"].append(dict(a["history"][-1],id=805,run_number=8))
        with self.assertRaisesRegex(g.Refused,"DUPLICATE_PREDECESSOR"):g.admit(**a)
        a=self.case(True);a["history"][0]=dict(a["current"],head_sha="f"*40)
        with self.assertRaisesRegex(g.Refused,"INCONSISTENT_RUN_HISTORY"):g.admit(**a)

    def test_fixed_github_routes_and_complete_history(self):
        days,_,_=g.calendar(self.case(True)["policy"],"schedule")
        self.assertTrue(g.valid_history_endpoint(g.history_path(days)))
        for url in ("pulls/1/files","pulls/0","actions/runs/1/jobs?per_page=100&filter=all",
                    g.history_path(days).replace("2026-11-29","2026-11-01"),
                    g.history_path(days).replace("2026-11-29","2026-13-30"),
                    g.history_path(days)+"&page=2"):
            self.assertFalse(g.valid_history_endpoint(url),url)
        for count,rows in [(2,[{"id":1}]),(2,[{"id":1},{"id":1}]),(101,[{"id":i} for i in range(101)])]:
            with self.assertRaises(g.Refused):g.complete_history({"total_count":count,"workflow_runs":rows},"workflow_runs")

    def test_changed_commissioned_or_predecessor_source_refuses(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        a=self.case(True,1,True)
        anchor=a["history"][-1];anchor["head_sha"]="e"*40
        def compare(args, **kwargs):
            return SimpleNamespace(returncode=int(args[3] == anchor["head_sha"]))
        with patch.object(g.subprocess,"run",side_effect=compare):
            with self.assertRaisesRegex(g.Refused,"COMMISSIONED_EXECUTABLE_CHANGED"):
                g.check_daily_sources(ROOT,a["env"]["GITHUB_SHA"],a["policy"],a["manual"],a["history"])

    def test_reviewed_merge_exactness(self):
        from unittest.mock import patch
        a=self.case();p=a["policy"];commit=p.pop("source_sha");candidate="b"*40
        p.update(source_pr=12,reviewed_head_sha=candidate)
        pr=dict(number=12,merged=True,merge_commit_sha=commit,head={"sha":candidate,"repo":{"id":g.REPOSITORY_ID}},
                base={"ref":"main","repo":{"id":g.REPOSITORY_ID}})
        for field,value in ((None,None),("merged",False),("merge_commit_sha","f"*40),("number",13),
                            ("base",{"ref":"other","repo":{"id":g.REPOSITORY_ID}}),
                            ("head",{"sha":candidate,"repo":{"id":1}}),("head",{"sha":"f"*40,"repo":{"id":g.REPOSITORY_ID}})):
            obj=pr if not field else dict(pr,**{field:value})
            with patch.object(g,"github",return_value=obj),patch.object(g.subprocess,"check_output",return_value=" ".join([commit,"c"*40,candidate])):
                if field:
                    with self.assertRaises(g.Refused):g.admit(**a)
                else:self.assertEqual(g.admit(**a)["status"],"ADMITTED")
        with patch.object(g,"github",return_value=pr),patch.object(g.subprocess,"check_output",return_value=commit+" "+"c"*40):
            with self.assertRaisesRegex(g.Refused,"MERGE_PARENTS"):g.admit(**a)

    def test_initial_refusal_never_forgives_a_spent_or_missing_receipt(self):
        from unittest.mock import patch
        a=self.case();current=a["current"]
        unused=dict(current,id=10095,run_number=10,event="schedule",status="completed",conclusion="failure",
                    created_at="2026-11-29T19:55:00Z")
        current["run_number"]=a["policy"]["run_number"]=11;a["env"]["GITHUB_RUN_NUMBER"]="11";a["history"].append(unused)
        workflow = (ROOT / g.WORKFLOW).read_text()
        prepare = workflow.split("  prepare-candidate:\n")[1].split("  publish-to-main:\n")[0]
        names = ["Set up job"] + [line.strip()[8:] for line in prepare.splitlines()
                                  if line.startswith("      - name: ")] + ["Post Check out source event", "Complete job"]
        common = dict(run_id=unused["id"], run_attempt=1, status="completed", head_sha=unused["head_sha"],
                      head_branch="main")
        jobs = [dict(common, id=i, name=name, steps=[], conclusion="skipped") for i, name in
                enumerate(("prepare-candidate", "refuse-private-acquisition", "publish-to-main"), start=1)]
        jobs[0]["conclusion"] = "failure"
        cleanup = {"Set up job", "Retain bounded SCAN control and accounting receipts",
                   "Post Check out source event", "Complete job"}
        for i, name in enumerate(names, start=1):
            result = "success" if name in cleanup else "skipped"
            if name in ("Check out source event", "Record fixed-label SCAN outcome"):
                result = "failure"
            jobs[0]["steps"].append(dict(name=name, number=i, conclusion=result, status="completed"))

        def admit(evidence, count=None):
            response = {"jobs": evidence, "total_count": len(evidence) if count is None else count}
            with patch.object(g, "github", return_value=response), patch.object(
                    g.subprocess, "check_output", return_value="b"*40):
                return g.admit(**a)["status"]

        self.assertEqual(admit(jobs), "ADMITTED")
        admission_failure = copy.deepcopy(jobs)
        admission_failure[0]["steps"][1]["conclusion"] = "success"
        admission_failure[0]["steps"][2]["conclusion"] = "failure"
        self.assertEqual(admit(admission_failure), "ADMITTED")
        manual = dict(unused, event="workflow_dispatch")

        def manual_proof(run, records):
            response = dict(jobs=records, total_count=len(records))
            with patch.object(g, "github", return_value=response), patch.object(
                    g.subprocess, "check_output", return_value="b"*40):
                g.initial_refusal(ROOT, run, recovery_event="workflow_dispatch")

        manual_proof(manual, admission_failure)
        for changed in (dict(run_attempt=2), dict(conclusion="success"), dict(status="in_progress"),
                        dict(event="schedule"), dict(head_branch="other"), dict(id=42)):
            with self.subTest(changed=changed), self.assertRaises(g.Refused):
                manual_proof(dict(manual, **changed), admission_failure)
        with self.assertRaises(g.Refused):
            manual_proof(manual, jobs)
        for name in ("Recheck admission and reserve this campaign once", "Build SCAN soil moisture latest feed",
                     "Upload validated SCAN publication candidate"):
            changed = copy.deepcopy(admission_failure)
            next(s for s in changed[0]["steps"] if s["name"] == name)["conclusion"] = "success"
            with self.assertRaises(g.Refused):
                manual_proof(manual, changed)

        # Removing, duplicating or running any skipped step invalidates the proof.
        for i, step in enumerate(jobs[0]["steps"]):
            for change in ("missing", "duplicate", "conclusion"):
                broken = copy.deepcopy(jobs)
                steps = broken[0]["steps"]
                if change == "missing":
                    del steps[i]
                elif change == "duplicate":
                    steps.append(dict(steps[i], number=len(steps)+1))
                else:
                    steps[i]["conclusion"] = "success" if step["conclusion"] != "success" else "skipped"
                with self.subTest(step=step["name"], change=change), self.assertRaises(g.Refused):
                    admit(broken)

        for i in range(3):
            for broken in (jobs[:i] + jobs[i+1:], jobs + [dict(jobs[i], id=99)]):
                with self.assertRaises(g.Refused):
                    admit(broken)
        for i, updates in ((2, {"conclusion": "success"}), (2, {"steps": jobs[0]["steps"]}),
                           (1, {"name": "unknown"}), (0, {"run_attempt": 2}), (0, {"run_id": 42}),
                           (0, {"status": "in_progress"}), (0, {"head_sha": "f"*40})):
            broken = copy.deepcopy(jobs)
            broken[i].update(updates)
            with self.assertRaises(g.Refused):
                admit(broken)
        with self.assertRaises(g.Refused):
            admit(jobs, count=4)
        with patch.object(g.subprocess, "check_output", side_effect=["a"*40, "b"*40]):
            with self.assertRaisesRegex(g.Refused, "UNKNOWN_PRIOR_ADMISSION_CODE"):
                g.initial_refusal(ROOT, unused)
        with self.assertRaises(g.Refused):
            g.initial_refusal(ROOT, dict(unused, run_attempt=2))
        a=self.case(True,1);a["history"][1]["conclusion"]="failure"
        with patch.object(g,"initial_refusal",side_effect=AssertionError("A failed approved date must not be excused")):
            with self.assertRaises(g.Refused):g.admit(**a)


    def test_run167_manual_provisioning_recovery(self):
        self.check_provisioning_recovery(
            167, 46102614945, "c7d2e95ee7388fa095c1746e98f04f3e8232d256",
            "d94b0f9d4c30c09024b7a3c3865bc777fff38bf2", "08826f11600a6052dfbc00e2c9e685b25d898c3f",
            (140848239270, 140848240374, 140849134424), 15245777656, 850,
            "sha256:0b2124d1cfba6b37a673c0d03095b2dbc25bd4287992fc2caa367714e0a01a08")

    def test_run170_manual_provisioning_recovery(self):
        self.check_provisioning_recovery(
            170, 46352577778, "c3f5c5ed2d3a85e9f035c5758178b8fd4f2d2321",
            "b7604061866eba3444b3368d45c13d6f13d9ff5a", "cd76e0c1485c7e5dfc251b3a3033642e8e97b333",
            (141629246221, 141629282844, 141630509220), 15346942706, 851,
            "sha256:b9ad8fbb81cdc7c940edf3f7d18f098b305df31f1121157e628928f486de986b")

    def check_provisioning_recovery(self, number, run_id, source, historical_supervisor,
                                    historical_guard, job_ids, artifact_id, size, digest):
        from unittest.mock import patch
        # Project the authenticated job and artifact responses onto guard inputs.
        # The archive digest covers the reviewed initial admission and final NOT_RUN.
        run = dict(id=run_id, run_number=number, run_attempt=1, workflow_id=g.WORKFLOW_ID,
                   repository={"id":g.REPOSITORY_ID}, head_repository={"id":g.REPOSITORY_ID},
                   path=g.WORKFLOW, head_sha=source, head_branch="main",
                   event="workflow_dispatch", status="completed", conclusion="failure")
        rows = (
            (1, "Set up job", "success"),
            (2, "Check out source event", "success"),
            (3, "Require finite manual or scheduled admission", "success"),
            (4, "Prefer Canonical Ubuntu APT mirror with Azure fallback", "success"),
            (5, "Set up R", "success"),
            (6, "Provision the supported bounded SCAN runtime", "failure"),
            (7, "Qualify actual Linux SCAN runtime without external egress", "skipped"),
            (8, "Prepare isolated SCAN candidate directory", "skipped"),
            (9, "Recheck admission and reserve this campaign once", "skipped"),
            (10, "Build SCAN soil moisture latest feed", "skipped"),
            (11, "Validate SCAN candidate", "skipped"),
            (12, "Describe SCAN candidate artifact", "skipped"),
            (13, "Record fixed-label SCAN outcome", "failure"),
            (14, "Upload validated SCAN publication candidate", "skipped"),
            (15, "Retain bounded SCAN control and accounting receipts", "success"),
            (30, "Post Check out source event", "success"),
            (31, "Complete job", "success"),
        )
        steps = [dict(number=n, name=name, conclusion=result, status="completed") for n,name,result in rows]
        common = dict(run_id=run["id"], run_attempt=1, head_sha=run["head_sha"], head_branch="main",
                      status="completed")
        jobs = [dict(common,id=job_ids[0],name="prepare-candidate",conclusion="failure",steps=steps),
                dict(common,id=job_ids[1],name="refuse-private-acquisition",conclusion="skipped",steps=[]),
                dict(common,id=job_ids[2],name="publish-to-main",conclusion="skipped",steps=[])]
        origin = dict(id=run["id"],head_sha=run["head_sha"],head_branch="main",
                      repository_id=g.REPOSITORY_ID,head_repository_id=g.REPOSITORY_ID)
        artifact = dict(id=artifact_id, name=f"scan-control-{run_id}-1", expired=False,
                        size_in_bytes=size, workflow_run=origin, digest=digest)
        endpoint = f"actions/runs/{run_id}/artifacts?per_page=100"

        def check(records=jobs, artifacts=None, event="workflow_dispatch", ancestor=True,
                  supervisor=historical_supervisor, guard_blob=historical_guard):
            listing = [artifact] if artifacts is None else artifacts
            routes = {f"actions/runs/{run['id']}/jobs?filter=all&per_page=100":
                      dict(jobs=records,total_count=len(records)),
                      endpoint:dict(artifacts=listing,total_count=len(listing))}
            def git_blob(args, **kwargs):
                if args[-1] == f"{source}:scripts/run_scan_operational.py":
                    return supervisor
                if args[-1] == f"{source}:scripts/scan_operational_guard.py":
                    return guard_blob
                return "b"*40

            with patch.object(g,"github",side_effect=routes.__getitem__), patch.object(
                    g.subprocess,"check_output",side_effect=git_blob), patch.object(
                    g.subprocess,"run",return_value=subprocess.CompletedProcess([], 0 if ancestor else 1)):
                g.initial_refusal(ROOT,run,recovery_event=event)

        check()
        for other_guard in ("e"*40, "b"*40):
            with self.assertRaisesRegex(g.Refused, "UNKNOWN_PRIOR_ADMISSION_CODE"):
                check(guard_blob=other_guard)
        # Even equality with HEAD cannot substitute for the reviewed supervisor.
        for other in ("e"*40, "b"*40):
            with self.subTest(supervisor=other), self.assertRaisesRegex(g.Refused, "UNKNOWN_PRIOR_ADMISSION_CODE"):
                check(supervisor=other)
        with patch.dict(run, id=42), self.assertRaisesRegex(g.Refused, "UNKNOWN_PRIOR_ADMISSION_CODE"):
            check()
        self.assertTrue(g.valid_history_endpoint(endpoint))
        self.assertFalse(g.valid_history_endpoint(endpoint.replace(str(run["id"]), "1")))
        for key, bad in (("id",1), ("head_sha","f"*40), ("run_number",168), ("run_attempt",2),
                         ("path","other"), ("workflow_id",1), ("head_repository",{"id":0})):
            with self.subTest(key=key), patch.dict(run,{key:bad}), self.assertRaises(g.Refused):
                check()
        for kwargs in (dict(event=None),dict(event="schedule"),dict(ancestor=False),
                       dict(records=[dict(jobs[0],id=42),*jobs[1:]]), dict(records=jobs[:-1]),dict(records=jobs+[jobs[-1]]),
                       dict(records=[*jobs[:2],dict(jobs[-1],conclusion="success")])):
            with self.assertRaises(g.Refused):
                check(**kwargs)
        for i, step in enumerate(steps):
            for variant in (steps[:i]+steps[i+1:], steps[:i]+[step]+steps[i:],
                            steps[:i]+[dict(step,conclusion="cancelled")]+steps[i+1:]):
                with self.subTest(step=step["name"]), self.assertRaises(g.Refused):
                    check([dict(jobs[0],steps=variant),*jobs[1:]])
        with self.assertRaises(g.Refused):
            check([dict(jobs[0],steps=[steps[1],steps[0],*steps[2:]]),*jobs[1:]])
        for listing in ([],[artifact,artifact],[artifact,dict(artifact,id=42)],
                        [dict(artifact,expired=True)],[dict(artifact,digest="sha256:"+"f"*64)],
                        [dict(artifact,workflow_run=dict(origin,repository_id=42))],
                        [dict(artifact,name="scan-candidate")],[dict(artifact,id=1)]):
            with self.assertRaises(g.Refused):
                check(artifacts=listing)

    def test_owner_bound_manual_recovery_and_intervening_crons(self):
        from unittest.mock import patch, call
        a = self.case()
        current, anchor = a["current"], a["history"][1]
        anchor.update(event="workflow_dispatch", conclusion="failure")
        earlier = dict(anchor, id=2001, run_number=10, event="schedule", created_at="2026-11-29T18:00:00Z")
        current["run_number"] = a["policy"]["run_number"] = 11
        a["env"]["GITHUB_RUN_NUMBER"] = "11"
        a["history"].append(earlier)
        raw = json.dumps(dict(schema="scan-c13r-finite-1", kind="pilot", dates=[d.isoformat() for d in g.PILOT_DATES]))
        a["env"]["SCAN_DAILY_PILOT_JSON"] = raw
        recovery = dict(run_number=anchor["run_number"], source_sha=anchor["head_sha"],
                        out_of_campaign_run_ids=[earlier["id"]], daily_policy_sha256=hashlib.sha256(raw.encode()).hexdigest())
        a["policy"]["manual_recovery"] = recovery
        with patch.object(g, "initial_refusal") as proof:
            self.assertEqual(g.admit(**a)["status"], "ADMITTED")
            self.assertEqual(proof.call_args_list, [
                call(ROOT, anchor, recovery_event="workflow_dispatch"),
                call(ROOT, earlier, recovery_event="schedule")])
            for field, bad in (("run_number", 8), ("source_sha", "f"*40),
                               ("out_of_campaign_run_ids", []), ("out_of_campaign_run_ids", [True]),
                               ("daily_policy_sha256", "b"*64)):
                with self.subTest(field=field), patch.dict(recovery, {field: bad}), self.assertRaises(g.Refused):
                    g.admit(**a)
            with patch.dict(a["policy"], predecessor_run_id=earlier["id"]), self.assertRaises(g.Refused):
                g.admit(**a)
            with patch.dict(earlier, run_number=12), self.assertRaisesRegex(g.Refused, "INCOMPLETE_SUCCESSION"):
                g.admit(**a)
            daily = self.case(True)["policy"]
            daily["dates"] = ["2026-11-29"]
            daily["expires_utc"] = g.scheduled_window(dt.date(2026,11,29),daily["window_minutes"])[2].strftime("%Y-%m-%dT%H:%M:%SZ")
            raw = json.dumps(daily)
            with patch.dict(a["env"], SCAN_DAILY_PILOT_JSON=raw), patch.dict(
                    recovery, daily_policy_sha256=hashlib.sha256(raw.encode()).hexdigest()), self.assertRaisesRegex(
                        g.Refused, "PRIOR_CAMPAIGN_FAILED_OR_UNKNOWN"):
                g.admit(**a)
        scheduled = self.case(True)
        scheduled["policy"]["manual_recovery"] = recovery
        with self.assertRaisesRegex(g.Refused, "UNDECLARED_POLICY_OR_MODE"):
            g.admit(**scheduled)

    def test_safe_github_infrastructure_diagnostics(self):
        from unittest.mock import patch
        secret = "private diagnostic fixture"
        routes = [("actions/runs/12", "GITHUB_RUN_DETAIL"), ("pulls/1", "GITHUB_REVIEWED_PR"),
                  ("actions/runs/12/jobs?filter=all&per_page=100", "GITHUB_PRIOR_JOBS"),
                  (g.RUN167_ARTIFACTS, "GITHUB_PRIOR_CONTROL"),
                  (g.RUN170_ARTIFACTS, "GITHUB_PRIOR_CONTROL"),
                  (g.history_path([dt.date(2026,11,25)], recovery=True), "GITHUB_RUN_HISTORY")]
        for route, stage in routes:
            with patch.dict(os.environ, GH_TOKEN=secret), patch.object(g.urllib.request, "build_opener") as opener:
                opener.return_value.open.side_effect = g.urllib.error.HTTPError(route, 403, secret, {}, None)
                with self.assertRaises(g.Refused) as caught:
                    g.github(route)
                self.assertEqual(str(caught.exception), stage + "_HTTP_403")
                opener.return_value.open.side_effect = g.urllib.error.URLError(secret)
                with self.assertRaises(g.Refused) as caught:
                    g.github(route)
                self.assertEqual(str(caught.exception), stage + "_TRANSPORT")

    def test_normal_entrypoint_both_phases_and_fail_closed_receipts(self):
        from contextlib import ExitStack
        from unittest.mock import patch
        from types import SimpleNamespace
        head = subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip()
        for scenario in ("manual","daily","absent","disabled","old_expired","short_fit","disk","memory",
                         "runtime","qualification","expired_during_lookup","incomplete_history","malformed_history"):
            daily = scenario in ("daily","runtime","old_expired")
            a = self.case(daily)
            p,env,current = a["policy"],a["env"],a["current"]
            env["GITHUB_SHA"] = current["head_sha"] = head
            p["code_sha256"] = g.code_pins(ROOT)
            runtime = dict(R="4.6.1",selected={k:{"version":v} for k,v in
                           [("soilDB","2.9.2"),("httr","1.4.9"),("curl","8.1.0")]},reused_platform_packages={})
            if daily:
                a["manual"]["head_sha"]=p["manual_source_sha"]=head
                p["runtime_signature"] = "f"*64 if scenario=="runtime" else g.runtime_signature(runtime)
            else:
                p["source_sha"]=head
            if scenario=="disabled":p["approved"]=False
            if scenario=="old_expired":p=self.case()["policy"] | {"schema":"scan-c13r-finite-1"}
            if scenario=="short_fit":
                p["not_after_utc"]="2026-11-30T00:55:00Z";p["release_not_after_utc"]="2026-11-30T01:05:00Z"
            expected=g.history_path(g.calendar(a["policy"],env["GITHUB_EVENT_NAME"])[0]) if scenario!="disabled" else None
            calls=[]
            def hosted(path):
                calls.append(path)
                if path==f"actions/runs/{current['id']}":return current
                if daily and path==f"actions/runs/{a['manual']['id']}":return a["manual"]
                if path==expected and scenario=="malformed_history":return {"private diagnostic fixture": []}
                if path==expected:return dict(total_count=len(a["history"])+int(scenario=="incomplete_history"),workflow_runs=a["history"])
                raise AssertionError(path)
            class Clock(dt.datetime):
                @classmethod
                def now(cls,tz=None):
                    if scenario=="expired_during_lookup" and calls:return a["now"]+dt.timedelta(days=1)
                    return a["now"]
            read_text=pathlib.Path.read_text
            def system_text(path,*args,**kwargs):
                if str(path)=="/proc/meminfo":return f"MemAvailable: {0 if scenario=='memory' else 8000000} kB"
                return read_text(path,*args,**kwargs)
            with self.subTest(scenario=scenario),tempfile.TemporaryDirectory() as tmp,ExitStack() as ctx:
                root=pathlib.Path(tmp)
                env.update(RUNNER_TEMP=tmp,GITHUB_ENV=str(root/"env"),GITHUB_OUTPUT=str(root/"output"))
                env["SCAN_DAILY_PILOT_JSON" if daily else "SCAN_LIVE_APPROVAL_JSON"]="" if scenario=="absent" else json.dumps(p)
                ctx.enter_context(patch.dict(os.environ,env,clear=True))
                ctx.enter_context(patch.object(pathlib.Path,"cwd",return_value=ROOT))
                ctx.enter_context(patch.object(pathlib.Path,"read_text",system_text))
                ctx.enter_context(patch.object(g.dt,"datetime",Clock))
                ctx.enter_context(patch.object(g,"github",side_effect=hosted))
                ctx.enter_context(patch.object(g.shutil,"disk_usage",return_value=SimpleNamespace(free=0 if scenario=="disk" else 20*1024**3)))
                control=root/"scan-control"
                for phase in ("initial","pre-acquisition"):
                    if phase=="pre-acquisition":
                        (control/"hosted-qualification.json").write_text(json.dumps(dict(status="FAIL" if scenario=="qualification" else "PASS",platform="linux",source_sha=head)))
                        (control/"runtime-lock.json").write_text(json.dumps(runtime))
                    should_fail=(scenario not in ("manual","daily","runtime","qualification") or
                                 phase=="pre-acquisition" and scenario in ("runtime","qualification"))
                    with patch.object(sys,"argv",["guard",phase]):
                        if should_fail:
                            with self.assertRaises(SystemExit):g.main()
                        else:g.main()
                    receipt=json.loads((control/f"approval-{phase}.json").read_bytes())
                    if should_fail:
                        self.assertNotEqual(receipt["status"],"ADMITTED")
                        if scenario=="malformed_history":
                            self.assertEqual(receipt["status"], "RUN_HISTORY_INVALID_STRUCTURE")
                        self.assertFalse((control/"campaign-reservation.json").exists())
                        if scenario in ("absent","disabled","old_expired"):self.assertFalse(calls)
                        break
                    self.assertEqual(receipt["status"],"ADMITTED")
                    self.assertEqual(receipt["source_sha"],head)
                    if phase=="pre-acquisition":
                        self.assertEqual(receipt["runtime_signature"],g.runtime_signature(runtime))
                        self.assertEqual(json.loads((control/"campaign-reservation.json").read_bytes())["state"],"UNKNOWN_RESERVED_BEFORE_LAUNCH")
                        self.assertEqual(calls.count(expected),2)



class StandingTests(unittest.TestCase):
    def setUp(self):
        from scan_soil_moisture_publisher import ALLOWLIST
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.paths = ALLOWLIST
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        (self.root / "source").write_text("fixture")
        self.commit_day = "2026-12-02"
        self.source = self.commit("Source")
        self.products("2026-12-01")
        self.base = self.commit(g.SUBJECT)
        self.anchor = self.run_row(1, "2026-12-02", "workflow_dispatch", self.source)
        self.policy = dict(approved=True, schema=g.STANDING, kind="standing", code_sha256={p:"b"*64 for p in g.CODE_PATHS},
                           budgets=g.BUDGETS, acquire_only=False, first_day="2026-12-03", reviewed_source=self.base,
                           predecessor_commit=self.base, predecessor_source=self.source, predecessor_run_id=self.anchor["id"],
                           runtime_signature="f"*64)
        self.raw = json.dumps(self.policy)
        self.digest = hashlib.sha256(self.raw.encode()).hexdigest()
        self.current = self.run_row(2, "2026-12-05", "schedule", self.base, active=True)
        self.history = [self.anchor, self.current]
        self.jobs = {self.anchor["id"]: self.make_jobs(self.anchor)}
        self.states = {}
        self.workflow_state = "active"
        self.control = None
        api = patch.object(g, "github", side_effect=self.api)
        api.start()
        self.addCleanup(api.stop)
        remote = patch.object(g, "live_main", side_effect=lambda root: self.git("rev-parse", "HEAD"))
        remote.start()
        self.addCleanup(remote.stop)

    def git(self, *args, env=None):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True, env=env).strip()

    def commit(self, subject):
        clock = dict(os.environ, GIT_AUTHOR_DATE=self.commit_day+"T18:23:00Z", GIT_COMMITTER_DATE=self.commit_day+"T18:23:00Z")
        self.git("add", ".")
        self.git("commit", "-qm", subject, env=clock)
        return self.git("rev-parse", "HEAD")

    def products(self, cutoff):
        for path in self.paths:
            dest = self.root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(json.dumps({"source_cutoff_date":cutoff}) if "summary" in path.name else cutoff)
        return g.bundle_digest({str(p):hashlib.sha256((self.root/p).read_bytes()).hexdigest() for p in self.paths})

    def run_row(self, number, date, event, source, active=False):
        repo = {"id":g.REPOSITORY_ID}
        return dict(id=number+9000, run_number=number, event=event, head_sha=source, head_branch="main",
                    workflow_id=g.WORKFLOW_ID, path=g.WORKFLOW, run_attempt=1, head_repository=repo, repository=repo,
                    created_at=date+"T18:00:00Z", status="in_progress" if active else "completed",
                    conclusion=None if active else "success")

    def make_jobs(self, run):
        def job(i, name, steps):
            day = run["created_at"][:10]
            return dict(id=run["id"]*10+i, run_id=run["id"], run_attempt=1, head_sha=run["head_sha"], head_branch="main",
                        name=name, status="completed", conclusion="success" if steps else "skipped",
                        started_at=day+("T18:20:00Z" if i == 3 else "T18:00:00Z"),
                        completed_at=day+("T18:30:00Z" if i == 3 else "T18:10:00Z"),
                        steps=[dict(number=i+1, name=s, conclusion="success", status="completed") for i,s in enumerate(steps)])
        return [job(1,"prepare-candidate",g.PREP_STEPS), job(2,"refuse-private-acquisition",()),
                job(3,"publish-to-main",g.PUBLISH_STEPS)]

    def api(self, path):
        if path == g.WORKFLOW_STATE:
            return dict(id=g.WORKFLOW_ID, path=g.WORKFLOW, state=self.workflow_state)
        if path.endswith("/artifacts?per_page=100"):
            return dict(total_count=1 if self.control else 0, artifacts=[self.control] if self.control else [])
        if path.startswith("actions/runs/"):
            jobs = self.jobs[int(path.split("/")[2])]
            return dict(total_count=len(jobs), jobs=jobs)
        self.assertTrue(g.valid_history_endpoint(path, standing=True), path)
        rows = self.states.get(path, [])
        return dict(total_count=len(rows), workflow_runs=rows)

    def standing_env(self):
        row = self.current
        return dict(GITHUB_ACTIONS="true", GITHUB_REPOSITORY=g.REPOSITORY, GITHUB_REF="refs/heads/main", GITHUB_REF_TYPE="branch",
                 GITHUB_WORKFLOW_REF=g.REPOSITORY+"/"+g.WORKFLOW+"@refs/heads/main", GITHUB_RUN_ATTEMPT="1",
                 GITHUB_EVENT_NAME="schedule", GITHUB_RUN_NUMBER=str(row["run_number"]), GITHUB_RUN_ID=str(row["id"]),
                 GITHUB_SHA=row["head_sha"], SCAN_PROVIDER_HOLD="false", SCAN_ACQUIRE_ONLY="false",
                 SCAN_DAILY_PILOT_JSON=self.raw, SCAN_SCHEDULE=g.TRIGGERS[1], SCAN_NRCS_CLEARANCE="schedule/standing/"+self.digest)

    def admit(self, now=None, **override):
        env = dict(self.standing_env(), **override)
        now = now or g.stamp(self.current["created_at"]) + dt.timedelta(minutes=15)
        return g.admit(self.policy, env, now, self.policy["code_sha256"], self.current, self.history, root=self.root)

    def test_verified_duplicate_keeps_event_day_outside_acquisition_window(self):
        # The manual anchor already delivered the event's cutoff. The next
        # policy's first acquisition day can legitimately be tomorrow.
        self.current["created_at"] = "2026-12-03T04:18:39Z"
        with patch.object(g, "shared_provider_available") as peers:
            for clock in ("04:22:18", "05:15:00", "08:01:00"):
                with self.subTest(clock=clock):
                    r = self.admit(now=g.stamp("2026-12-03T"+clock+"Z"))
                    self.assertEqual((r["status"], r["source_cutoff_date"], r["predecessor_commit"]),
                                     ("ALREADY_DELIVERED", "2026-12-01", self.base))
            for env in ({"SCAN_PROVIDER_HOLD":"true"}, {"SCAN_NRCS_CLEARANCE":""}):
                with self.assertRaises(g.Refused):
                    self.admit(**env)
            with self.assertRaisesRegex(g.Refused, "DAILY_WINDOW_CLOSED"):
                self.admit(now=g.stamp("2026-12-03T04:18:38Z"))
            with patch.dict(self.policy, first_day="invalid"), self.assertRaisesRegex(g.Refused, "INVALID_DATE"):
                self.admit()
            peers.assert_not_called()

    def test_undelivered_cutoff_requires_open_event_day(self):
        self.current["created_at"] = "2026-12-05T18:00:00Z"
        for first, clock in (("2026-12-06", "2026-12-05T18:10:00Z"),
                             ("2026-12-05", "2026-12-06T13:45:00Z"),
                             ("2026-12-05", "2026-12-06T14:30:00Z")):
            with self.subTest(first=first, clock=clock), patch.dict(self.policy, first_day=first), \
                    patch.object(g, "shared_provider_available") as peers:
                with self.assertRaisesRegex(g.Refused, "DAILY_WINDOW_CLOSED"):
                    self.admit(now=g.stamp(clock))
                peers.assert_not_called()

    def test_duplicate_output_is_initial_only(self):
        self.current["created_at"] = "2026-12-03T04:18:39Z"
        env = dict(self.standing_env(), RUNNER_TEMP=str(self.root), GITHUB_OUTPUT=str(self.root/"output"))
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return g.stamp("2026-12-03T04:22:18Z")
        def api(path):
            if path == "actions/runs/"+str(self.current["id"]):
                return self.current
            if path == g.RECENT:
                return {"total_count":len(self.history), "workflow_runs":self.history}
            return self.api(path)
        with patch.dict(os.environ, env), patch.object(g.dt, "datetime", Clock), \
                patch.object(pathlib.Path, "cwd", return_value=self.root), patch.object(g, "github", side_effect=api), \
                patch.object(g, "code_pins", return_value=self.policy["code_sha256"]):
            # main reads the event HEAD from its process working directory.
            from contextlib import chdir
            with chdir(self.root), patch.object(sys, "argv", ["guard", "initial"]):
                g.main()
            with chdir(self.root), patch.object(sys, "argv", ["guard", "pre-acquisition"]), \
                    self.assertRaisesRegex(SystemExit, "PREDECESSOR_CHANGED_DURING_PREPARATION"):
                g.main()
        self.assertEqual((self.root/"output").read_text(), "no_work=true\n")
        control = self.root/"scan-control"
        self.assertEqual(json.loads((control/"approval-initial.json").read_text())["source_cutoff_date"], "2026-12-01")
        self.assertEqual({p.name for p in control.iterdir()}, {"approval-initial.json", "approval-pre-acquisition.json"})

    def test_standing_uses_current_qualified_runtime(self):
        versions = {"soilDB": "2.9.2", "httr": "1.4.9", "curl": "8.1.0"}
        def package(name, version, digest):
            archive = f"{name}_{version}.tar.gz"
            return dict(version=version, archive=archive, sha256=digest, url="https://cran.r-project.org/src/contrib/"+archive)
        runtime = dict(R="4.6.1", selected={n: package(n, v, g.CORE_ARCHIVES[n]) for n,v in versions.items()},
                       reused_platform_packages={})
        q = dict(runtime={"R": "4.6.1", "packages": versions}, external_egress_denied=True, provider_requests=0)
        policy = {"kind": "standing"}
        runtime["selected"]["openssl"] = package("openssl", "2.6.0", "a"*64)
        old = g.qualified_runtime(policy, runtime, q)
        runtime["selected"]["openssl"] = package("openssl", "3.0.0", "b"*64)
        self.assertNotEqual(old, g.qualified_runtime(policy, runtime, q))
        for target, change, reason in (
                (policy, {"runtime_signature":old}, "RUNTIME_CHANGED"),
                (runtime, {"R":"4.6.0"}, "RUNTIME_R_CHANGED"),
                (runtime["selected"]["curl"], {"version":"8.0.0"}, "RUNTIME_PACKAGE_CHANGED"),
                (runtime["selected"]["httr"], {"sha256":"c"*64}, "RUNTIME_ARCHIVE_CHANGED"),
                (runtime["selected"]["openssl"], {"url":"unexpected"}, "RUNTIME_LOCK_INCOMPLETE"),
                (q, {"external_egress_denied":False}, "HOSTED_QUALIFICATION_MISSING"),
                (q, {"runtime":{}}, "HOSTED_QUALIFICATION_MISSING")):
            with self.subTest(change=change), patch.dict(target, change), self.assertRaisesRegex(g.Refused,reason):
                g.qualified_runtime(policy, runtime, q)

    def test_classified_runtime_refusal_requires_original_archive(self):
        import io, zipfile
        failed = self.run_row(2, "2026-12-04", "workflow_dispatch", self.base)
        failed["conclusion"] = "failure"
        jobs = self.make_jobs(failed)
        prep, _, pub = jobs
        prep["conclusion"] = "failure"
        outcomes = ["success"]*8 + ["failure"] + ["skipped"]*3 + ["failure","skipped"] + ["success"]*3
        for step, result in zip(prep["steps"], outcomes):
            step["conclusion"] = result
        pub.update(steps=[],conclusion="skipped")
        self.jobs[failed["id"]] = jobs
        initial = dict(status="ADMITTED",kind="standing",provider_invoked_by_guard=False,policy_sha256=self.digest,
                       run_id=str(failed["id"]), run_attempt="1", source_sha=self.base, budgets=g.BUDGETS)
        receipts = {"approval-initial.json":initial, "approval-pre-acquisition.json":dict(initial,status="RUNTIME_CHANGED"),
                    "hosted-qualification.json":dict(source_sha=self.base,status="PASS",platform="linux",
                                                    external_egress_denied=True,provider_requests=0),
                    "runtime-lock.json":{"R":"4.6.1","selected":{"curl":{"version":"8.1.0"}}},
                    "failure-summary.json":dict(schema="scan-safe-failure-1",outcome="NOT_RUN", acquisition_supervision="MISSING",
                        runtime_status="UNVERIFIED", account_refusal="UNVERIFIED", build_step="skipped",
                        validation_step="skipped",metadata_step="skipped")}
        def build():
            buf = io.BytesIO()
            with zipfile.ZipFile(buf,"w") as z:
                for k,v in receipts.items():z.writestr(k,json.dumps(v))
            return buf.getvalue()
        def check(corrupt=False):
            data=build()
            self.control=dict(id=777, name=f"scan-control-{failed['id']}-1",expired=False,size_in_bytes=len(data),
                digest="sha256:"+hashlib.sha256(data).hexdigest(),workflow_run=dict(id=failed["id"],head_sha=self.base,
                head_branch="main",repository_id=g.REPOSITORY_ID,head_repository_id=g.REPOSITORY_ID))
            actual=subprocess.check_output
            def read(argv, **opts):
                if argv[:2]==["gh","api"]:return b"wrong" if corrupt else data
                return actual(argv,**opts)
            with patch.object(subprocess,"check_output",side_effect=read):
                return g.verify_standing_history(self.root,failed,self.base,self.source,None,policy_digest=self.digest)
        self.assertIsNone(check())
        for obj, change in [(receipts, {"campaign-reservation.json":{}}), (receipts, {"runtime-account.json":{}}),
                            (receipts["approval-pre-acquisition.json"], {"status":"RUNNER_OUTPUTS_IO_ERROR"}),
                            (initial, {"source_sha":"1"*40}), (initial, {"policy_sha256":"e"*64}),
                            (receipts["failure-summary.json"], {"outcome":"UNKNOWN"})]:
            with self.subTest(change=change), patch.dict(obj,change), self.assertRaises(g.Refused):
                check()
        with self.assertRaisesRegex(g.Refused,"CHANGED_REFUSAL_ARCHIVE"):
            check(True)
        with patch.dict(prep["steps"][9],conclusion="success"), self.assertRaises(g.Refused):
            check()

    def test_manual_refresh_shares_standing_source_and_budget(self):
        expected = self.admit()
        with patch.dict(self.current,event="workflow_dispatch"):
            mode = dict(GITHUB_EVENT_NAME="workflow_dispatch",SCAN_SCHEDULE="",SCAN_REQUESTED_CUTOFF="")
            self.assertEqual(self.admit(**mode), expected)
            for field in (dict(SCAN_REQUESTED_CUTOFF="2026-12-01"), dict(SCAN_ACQUIRE_ONLY="true"),
                          dict(SCAN_NRCS_CLEARANCE=""), dict(SCAN_PROVIDER_HOLD="true")):
                with self.assertRaises(g.Refused):
                    self.admit(**dict(mode,**field))

    def test_delayed_backup_missed_days_revocation_and_source(self):
        receipt = self.admit()
        self.assertEqual((receipt["predecessor_commit"],receipt["source_cutoff_date"]),(self.base,"2026-12-04"))
        self.assertEqual(receipt["release_not_after_utc"],"2026-12-06T14:30:00Z")
        for env in ({"SCAN_PROVIDER_HOLD":"true"},{"SCAN_NRCS_CLEARANCE":""},{"SCAN_SCHEDULE":"unknown"}):
            with self.assertRaises(g.Refused): self.admit(**env)
        self.workflow_state="disabled_manually"
        with self.assertRaisesRegex(g.Refused,"REVOKED"): self.admit()
        self.workflow_state="active"
        coded=self.root/"scripts/scan_operational_guard.py"
        coded.parent.mkdir()
        coded.write_text("changed")
        self.commit("Unreviewed change")
        with self.assertRaisesRegex(g.Refused,"SOURCE_CHANGED"): self.admit()

    def test_rolling_published_bytes_duplicate_and_next_day(self):
        # Once a new-digest generation exists, its history is sufficient even
        # when the original control artifact and manual anchor have aged out.
        self.policy["prior_standing"] = dict(generation=self.base, reviewed_source=self.source, policy_sha256="c"*64)
        self.raw = json.dumps(self.policy)
        self.digest = hashlib.sha256(self.raw.encode()).hexdigest()
        run=self.current
        run.update(status="completed",conclusion="success")
        self.jobs[run["id"]]=self.make_jobs(run)
        self.commit_day = "2026-12-05"
        bundle=self.products("2026-12-04")
        commit=self.commit(f"{g.SUBJECT} (run {run['id']}/1) {self.digest} {self.base} {bundle}")
        self.current=self.run_row(3,"2026-12-05","schedule",commit,active=True)
        self.history=[run,self.current]  # the manual anchor has aged out
        for earlier, later in (("workflow_dispatch","schedule"), ("schedule","workflow_dispatch")):
            with patch.dict(run,event=earlier), patch.dict(self.current,event=later):
                mode=dict(GITHUB_EVENT_NAME=later, SCAN_SCHEDULE=g.TRIGGERS[0] if later=="schedule" else "")
                self.assertEqual(self.admit(**mode)["status"],"ALREADY_DELIVERED")
        # Same eligible day, exactly at the acquisition deadline.
        self.assertEqual(self.admit(now=g.stamp("2026-12-06T05:15:00Z"))["status"], "ALREADY_DELIVERED")
        duplicate = self.current
        duplicate.update(status="completed", conclusion="success")
        jobs = self.make_jobs(duplicate)
        for step in jobs[0]["steps"][3:14]:
            step["conclusion"] = "skipped"
        jobs[2].update(steps=[], conclusion="skipped")
        self.jobs[duplicate["id"]] = jobs
        self.current = self.run_row(4, "2026-12-06", "schedule", commit, active=True)
        self.history = [run, duplicate, self.current]
        self.assertEqual(self.admit()["predecessor_commit"],commit)
        (self.root/self.paths[0]).write_text("altered")
        self.commit(f"{g.SUBJECT} (run {run['id']}/1) {self.digest} {commit} {bundle}")
        with self.assertRaisesRegex(g.Refused,"PUBLISHED_BYTES"): self.admit()

    def test_two_rebinds_without_delivery_then_rolling_anchor(self):
        import io, zipfile
        # A genuine-shaped rolling publication, then two source changes.
        producer = self.current
        producer.update(status="completed", conclusion="success")
        self.jobs[producer["id"]] = self.make_jobs(producer)
        self.commit_day = "2026-12-05"
        bundle = self.products("2026-12-04")
        generation = self.commit(f"{g.SUBJECT} (run {producer['id']}/1) {self.digest} {self.base} {bundle}")
        self.history = [producer]
        source = self.base
        publisher = self.root / "scripts/main_publisher.py"
        publisher.parent.mkdir(exist_ok=True)
        terms, controls, archives = [], {}, {}
        original = subprocess.check_output

        def download(argv, **kwargs):
            if argv[:2] == ["gh", "api"]:
                return archives[int(argv[2].split("/")[-2])]
            return original(argv, **kwargs)

        def evidence(path):
            if path.endswith("/artifacts?per_page=100"):
                return dict(total_count=1, artifacts=[controls[int(path.split("/")[2])]])
            return self.api(path)

        self.policy["prior_standing"] = dict(generation=generation, reviewed_source=source,
                                             policy_sha256=self.digest)
        with patch.object(g, "github", side_effect=evidence), patch.object(subprocess, "check_output", download):
            for number, event in ((3, "workflow_dispatch"), (4, "schedule")):
                row = self.run_row(number, self.commit_day, event, self.git("rev-parse", "HEAD"))
                row.update(actor=dict(id=7, login="fixture"), triggering_actor=dict(id=7, login="fixture"))
                jobs = self.make_jobs(row)
                self.jobs[row["id"]] = jobs
                jobs[2].update(steps=[], conclusion="skipped")
                for step in jobs[0]["steps"][3:14]:
                    step["conclusion"] = "skipped"
                receipt = dict(status="ALREADY_DELIVERED", kind="standing", run_id=str(row["id"]),
                               run_attempt="1", provider_invoked_by_guard=False, policy_sha256=self.digest,
                               budgets=g.BUDGETS, source_sha=row["head_sha"], predecessor_commit=generation,
                               source_cutoff_date="2026-12-04")
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w") as z:
                    z.writestr("approval-initial.json", json.dumps(receipt))
                data = archives[number] = buf.getvalue()
                controls[row["id"]] = dict(id=number, name=f"scan-control-{row['id']}-1", expired=False,
                    size_in_bytes=len(data), digest="sha256:"+hashlib.sha256(data).hexdigest(),
                    workflow_run=dict(id=row["id"], head_sha=row["head_sha"], head_branch="main",
                                      repository_id=g.REPOSITORY_ID, head_repository_id=g.REPOSITORY_ID))
                term = dict(through=number, reviewed_source=source, policy_sha256=self.digest)
                term["event_sha256"] = g.execution_seal(generation, term, [row])
                terms.append(term)
                publisher.write_text(f"# revision {number}")
                source = self.commit("Reviewed software upgrade")
                self.policy.update(reviewed_source=source, prior_executions_v1=terms)
                self.raw = json.dumps(self.policy)
                self.digest = hashlib.sha256(self.raw.encode()).hexdigest()
                self.current = self.run_row(number + 1, "2026-12-06", "schedule", source, active=True)
                self.history = self.history[:number-2] + [row, self.current]
                self.assertEqual(self.admit()["status"], "ADMITTED")
            for obj, change in ((terms[1], dict(through=3)), (terms[0], dict(extra=True)),
                                (terms[1], dict(policy_sha256="a"*64)), (terms[0], dict(through=True)),
                                (row["actor"], dict(id=77)), (row, dict(run_attempt=2))):
                with patch.dict(obj, change), self.assertRaises(g.Refused):
                    self.admit()

        # After delivery the verified new anchor replaces both ranges. No old ZIP needed.
        successor = self.current
        successor.update(status="completed", conclusion="success")
        self.jobs[successor["id"]] = self.make_jobs(successor)
        self.commit_day = "2026-12-06"
        bundle = self.products("2026-12-05")
        rolled = self.commit(f"{g.SUBJECT} (run {successor['id']}/1) {self.digest} {generation} {bundle}")
        self.current = self.run_row(6, "2026-12-07", "schedule", rolled, active=True)
        self.history = [successor, self.current]
        self.assertEqual(self.admit()["predecessor_commit"], rolled)

    def test_prior_duplicate_requires_original_control_and_skipped_acquisition(self):
        import io, zipfile
        run = self.run_row(2, "2026-12-02", "workflow_dispatch", self.base)
        self.jobs[run["id"]] = self.make_jobs(run)
        prep, _, pub = self.jobs[run["id"]]
        pub.update(steps=[], conclusion="skipped")
        for step in prep["steps"][3:14]:
            step["conclusion"] = "skipped"
        publisher = self.root / "scripts/main_publisher.py"
        publisher.parent.mkdir(exist_ok=True)
        publisher.write_text("# changed publisher")
        reviewed = self.commit("Next publisher")
        prior = dict(reviewed_source=self.source, generation=self.base, policy_sha256=self.digest)
        receipt = dict(status="ALREADY_DELIVERED", kind="standing", run_id=str(run["id"]), run_attempt="1",
                       provider_invoked_by_guard=False, policy_sha256=self.digest, budgets=g.BUDGETS,
                       source_sha=self.base, predecessor_commit=self.base, source_cutoff_date="2026-12-01")
        files = {"approval-initial.json": receipt}

        def check():
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                for name, value in files.items():
                    z.writestr(name, json.dumps(value))
            data = buf.getvalue()
            self.control = dict(id=17, name=f"scan-control-{run['id']}-1", expired=False,
                                size_in_bytes=len(data), digest="sha256:"+hashlib.sha256(data).hexdigest(),
                                workflow_run=dict(id=run["id"], head_sha=self.base, head_branch="main",
                                                  repository_id=g.REPOSITORY_ID, head_repository_id=g.REPOSITORY_ID))
            actual = subprocess.check_output
            def read(argv, **opts):
                if argv[:2] == ["gh", "api"]:
                    return data
                return actual(argv, **opts)
            with patch.object(subprocess, "check_output", side_effect=read):
                return g.verify_standing_history(self.root, run, reviewed, self.source, prior)

        for event in ("schedule", "workflow_dispatch"):
            with patch.dict(run, event=event):
                self.assertIsNone(check())
        for obj, change in [(prior, dict(reviewed_source=reviewed)), (prior, dict(policy_sha256="c"*64)),
                            (receipt, dict(source_sha=reviewed)), (receipt, dict(status="ADMITTED")),
                            (files, {"campaign-reservation.json": {}}), (pub, dict(conclusion="success")),
                            (prep["steps"][8], dict(conclusion="success")), (prep["steps"][9], dict(conclusion="failure"))]:
            with self.subTest(change=change), patch.dict(obj, change), self.assertRaises(g.Refused):
                check()

    def test_settled_manual_anchor_authenticates_published_bundle_and_run(self):
        run = self.current
        run.update(event="workflow_dispatch", status="completed", conclusion="success")
        self.jobs[run["id"]] = self.make_jobs(run)
        self.commit_day = "2026-12-05"
        bundle = self.products("2026-12-04")
        commit = self.commit(f"{g.SUBJECT} (run {run['id']}/1) {self.digest} {self.base} {bundle}")
        prior = dict(generation=commit, reviewed_source=self.base, policy_sha256=self.digest)
        p = dict(self.policy, predecessor_run_id=run["id"], predecessor_source=run["head_sha"],
                 predecessor_commit=commit, prior_standing=prior)
        def prove():
            return g.generation_anchor(self.root, commit, p, "d"*64, [run])
        self.assertEqual(prove()[0], commit)
        for field, value in (("predecessor_run_id", 1), ("predecessor_source", "e"*40)):
            with patch.dict(p, {field: value}), self.assertRaisesRegex(g.Refused, "SETTLED_PREDECESSOR"):
                prove()
        with patch.dict(prior, policy_sha256="f"*64), self.assertRaisesRegex(g.Refused, "UNBOUND_PRODUCT"):
            prove()

    def test_creation_day_survives_midnight_and_dst_without_renewal(self):
        for day, hour in (("2026-12-13", 6), ("2027-03-14", 6), ("2027-11-07", 5)):
            start = g.stamp(day + f"T{hour:02}:00:00Z")
            self.current["created_at"] = start.strftime("%Y-%m-%dT%H:%M:%SZ")
            with patch.dict(self.current, event="workflow_dispatch"):
                grant = self.admit(start + dt.timedelta(hours=4), GITHUB_EVENT_NAME="workflow_dispatch",
                                   SCAN_SCHEDULE="", SCAN_REQUESTED_CUTOFF="")
            self.assertEqual(grant["release_not_after_utc"], day+"T14:30:00Z")
            self.assertEqual(grant["source_cutoff_date"], str(start.date()-2*g.DAY))
            self.current["created_at"] = day + "T10:00:00Z"
            self.assertEqual(self.admit()["source_cutoff_date"], str(start.date()-g.DAY))
        self.current["created_at"] = "2027-10-01T05:00:00Z"
        with self.assertRaisesRegex(g.Refused, "DAILY_WINDOW_CLOSED"):
            self.admit(g.stamp("2027-10-01T07:01:00Z"))
        self.current["created_at"] = "2027-10-01T07:01:00Z"
        with self.assertRaisesRegex(g.Refused, "CUTOFF_PRECEDES_CURRENT_WY"):
            self.admit()

    def test_overnight_publication_checks_original_cutoff_and_actual_reserve(self):
        from contextlib import chdir
        from scan_soil_moisture_publisher import SUMMARY_PATH, TRACE_SUMMARY_PATH
        self.current["created_at"] = "2026-12-13T06:00:00Z"
        grant = self.admit(g.stamp("2026-12-13T10:00:00Z"))
        folder = self.root/"scan-soil-moisture-candidate"
        for path in (SUMMARY_PATH, TRACE_SUMMARY_PATH):
            target = folder/"candidate"/path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"source_cutoff_date":"2026-12-11"}))
        (folder/"candidate-metadata.json").write_text(json.dumps({
            "files":[{"path":str(p),"sha256":"c"*64} for p in self.paths]}))
        env = dict(self.standing_env(), RUNNER_TEMP=str(self.root), SCAN_ADMITTED_DIGEST=self.digest,
                   SCAN_ADMITTED_PREDECESSOR=self.base, SCAN_ADMITTED_CUTOFF=grant["source_cutoff_date"],
                   SCAN_RELEASE_NOT_AFTER=grant["release_not_after_utc"])
        jobs = self.make_jobs(self.current)
        self.jobs[self.current["id"]] = jobs
        publisher = jobs[2]
        publisher.update(status="in_progress", started_at="2026-12-13T10:10:00Z")
        class Clock(dt.datetime):
            instant = g.stamp("2026-12-13T10:20:00Z")
            @classmethod
            def now(cls, tz=None):
                return cls.instant
        with chdir(self.root), patch.dict(os.environ, env), patch.object(dt, "datetime", Clock), \
                patch.object(sys, "argv", ["guard", "publication"]):
            g.main()
            g.require_publication_fit()  # Exactly ten minutes of job time left.
            for change in (dict(started_at="2026-12-13T10:09:59Z"), dict(started_at="2026-12-13T10:20:01Z"),
                           dict(head_sha="f"*40), dict(run_attempt=2), dict(status="completed")):
                with patch.dict(publisher, change), self.assertRaises(g.Refused):
                    g.require_publication_fit()
            publisher["started_at"] = "2026-12-13T13:51:00Z"
            Clock.instant = g.stamp("2026-12-13T13:59:59Z")
            g.require_publication_fit()
            Clock.instant += dt.timedelta(seconds=1)
            with self.assertRaisesRegex(g.Refused, "INSUFFICIENT_PUBLICATION_WINDOW"):
                g.require_publication_fit()
        receipt = json.loads((self.root/"scan-control/approval-publication.json").read_text())
        self.assertEqual(receipt["status"], "PUBLICATION_VERIFIED")

    def test_late_same_day_retains_budget_and_publication_reserve(self):
        self.current["created_at"] = "2026-12-13T05:41:24Z"
        now = g.stamp("2026-12-13T05:45:05Z")
        receipt = self.admit(now)
        self.assertEqual(receipt["source_cutoff_date"], "2026-12-11")
        self.assertEqual(receipt["not_after_utc"], "2026-12-13T13:45:00Z")
        self.assertEqual(receipt["release_not_after_utc"], "2026-12-13T14:30:00Z")
        self.assertGreater(g.stamp(receipt["release_not_after_utc"]) - now, dt.timedelta(hours=1) + g.RELEASE_FIT)
        self.current["created_at"] = "2027-05-01T04:05:00Z"
        self.assertEqual(self.admit()["release_not_after_utc"], "2027-05-01T14:30:00Z")

    def test_checkout_requires_positive_graph_and_empty_inventory(self):
        failed = self.run_row(2, "2026-12-03", "schedule", self.base)
        failed["conclusion"] = "failure"
        jobs = self.make_jobs(failed)
        jobs[0]["conclusion"] = "failure"
        jobs[2].update(steps=[], conclusion="skipped")
        self.jobs[failed["id"]] = jobs
        prefix = ["success","failure"] + ["skipped"] * 10
        steps = jobs[0]["steps"]
        def graph(results):
            for step, result in zip(steps, results):
                step["conclusion"] = result
        reviewed = self.base
        def check(prior=None):
            return g.verify_standing_history(self.root, failed, reviewed, self.source, None, prior_admission=prior)
        graph(prefix + ["skipped"]*3 + ["success"]*2)
        self.assertIsNone(check())
        for ix in (2,8,9,12,13,14,16):
            with patch.dict(steps[ix], conclusion="failure"), self.assertRaises(g.Refused):
                check()
        with patch.dict(steps[5],name="different"), self.assertRaises(g.Refused):
            check()
        self.control = {"id":1,"unexpected":True}
        with self.assertRaises(g.Refused):
            check()
        self.control = None
        graph(prefix + ["failure","skipped"] + ["success"]*3)
        with self.assertRaises(g.Refused):
            check()
        prior = dict(reviewed_source=self.source,policy_sha256="a"*64)
        with self.assertRaises(g.Refused):
            check(prior)
        workflow = self.root / g.WORKFLOW
        workflow.parent.mkdir(parents=True)
        workflow.write_text("new checkout graph")
        reviewed = self.commit("Reviewed checkout transition")
        self.assertIsNone(check(prior))
        with patch.dict(failed,run_attempt=2), self.assertRaises(g.Refused):
            check(prior)
        with patch.dict(steps[8],conclusion="success"), self.assertRaises(g.Refused):
            check(prior)

    def test_unspent_prefix_artifact_and_uncertain_reservation(self):
        failed=self.run_row(2,"2026-12-03","schedule",self.base)
        failed["conclusion"]="failure"
        jobs=self.make_jobs(failed)
        jobs[0]["conclusion"]="failure"
        results=["success"]*5+["failure"]+["skipped"]*6+["failure","skipped"]+["success"]*3
        for step,result in zip(jobs[0]["steps"],results): step["conclusion"]=result
        jobs[2].update(steps=[],conclusion="skipped")
        self.jobs[failed["id"]]=jobs
        self.current=self.run_row(3,"2026-12-05","schedule",self.base,active=True)
        self.history=[self.anchor,failed,self.current]
        with self.assertRaisesRegex(g.Refused,"MISSING_PRESPEND_CONTROL"): self.admit()
        self.control=dict(id=990,name=f"scan-control-{failed['id']}-1",expired=False,size_in_bytes=400,digest="sha256:"+"b"*64,
                          workflow_run=dict(id=failed["id"],head_sha=self.base,repository_id=g.REPOSITORY_ID,
                                            head_repository_id=g.REPOSITORY_ID))
        self.assertEqual(self.admit()["status"],"ADMITTED")
        for change in ({"expired": True}, {"name": "other-control"}, {"digest": "unknown"}):
            with self.subTest(change=change), patch.dict(self.control, change), self.assertRaisesRegex(g.Refused, "MISSING_PRESPEND_CONTROL"):
                self.admit()
        for index in (8,9,13):
            step=jobs[0]["steps"][index]
            step["conclusion"]="failure"
            with self.assertRaisesRegex(g.Refused,"SPEND_OR_UNKNOWN"): self.admit()
            step["conclusion"]="skipped"
        self.history.remove(failed)
        with self.assertRaisesRegex(g.Refused,"SUCCESSION"): self.admit()

    def test_provider_free_manual_refusal_leaves_daily_allowance_available(self):
        failed = self.run_row(2, "2026-12-05", "workflow_dispatch", self.base)
        failed["conclusion"] = "failure"
        jobs = self.make_jobs(failed)
        prepare, refusal, publish = jobs
        for job in (prepare, publish):
            job.update(steps=[], conclusion="skipped")
        names = ("Set up job", "Refuse acquisition without approved private custody", "Complete job")
        refusal.update(conclusion="failure", steps=[
            dict(number=i, name=name, conclusion=outcome, status="completed")
            for i, (name, outcome) in enumerate(zip(names, ("success", "failure", "success")), 1)])
        self.jobs[failed["id"]] = jobs
        self.current = self.run_row(3, "2026-12-05", "schedule", self.base, active=True)
        self.history = [self.anchor, failed, self.current]
        for event in ("schedule", "workflow_dispatch"):
            with patch.dict(self.current, event=event):
                self.assertEqual(self.admit(GITHUB_EVENT_NAME=event, SCAN_SCHEDULE=g.TRIGGERS[0]
                                            if event == "schedule" else "")["status"], "ADMITTED")
        for obj, change in ((failed, dict(event="schedule")), (failed, dict(run_attempt=2)),
                            (failed, dict(path="other")), (refusal, dict(head_sha="e"*40)),
                            (refusal, dict(id=prepare["id"])), (refusal, dict(steps=refusal["steps"][1:])),
                            (prepare, dict(conclusion="failure")), (publish, dict(conclusion="success"))):
            with self.subTest(change=change), patch.dict(obj, change), self.assertRaises(g.Refused):
                self.admit()
        with patch.dict(refusal["steps"][1], conclusion="success"), self.assertRaises(g.Refused):
            self.admit()
        self.control = dict(id=992, expired=True)
        with self.assertRaisesRegex(g.Refused, "UNEXPECTED_ACQUIRE_ONLY_ARTIFACT"):
            self.admit()

    def test_repeat_grant_requires_explicit_standing_reservation(self):
        plan = g.request_plan(ROOT, "2026-12-04")
        original = g.campaign_reservation(123, "2026-12-04", plan)
        self.assertNotIn("station_503_retry", original)
        self.assertFalse(g.station_repeat(self.policy))
        for value in (None, True, 1, "after-grid-v2"):
            with patch.dict(self.policy, station_503_retry=value), self.assertRaisesRegex(g.Refused, "UNAUTHORIZED"):
                self.admit()
        self.policy["station_503_retry"] = g.STATION_503
        self.raw = json.dumps(self.policy)
        self.digest = hashlib.sha256(self.raw.encode()).hexdigest()
        self.assertEqual(self.admit()["status"], "ADMITTED")
        with self.assertRaisesRegex(g.Refused,"PROVIDER_HOLD"):
            self.admit(SCAN_PROVIDER_HOLD="true")
        with self.assertRaisesRegex(g.Refused,"CLEARANCE"):
            self.admit(SCAN_NRCS_CLEARANCE="schedule/standing/"+"0"*64)
        reserved = g.campaign_reservation(123, "2026-12-04", plan, g.station_repeat(self.policy))
        self.assertEqual(reserved, dict(original, station_503_retry=g.STATION_503))
        path = self.root / "campaign-reservation.json"
        g.durable(path, reserved)
        with self.assertRaises(FileExistsError):
            g.durable(path, original)
        self.assertEqual(json.loads(path.read_bytes()), reserved)

    def test_repeat_failure_charges_only_its_day(self):
        self.check_charged_day(repeat=True)

    def test_accounted_failure_charges_only_its_day(self):
        self.check_charged_day(repeat=False)

    def test_validated_upload_is_spent_only_before_any_possible_write(self):
        self.check_charged_day(repeat=True, validated=True)

    def check_charged_day(self, repeat, validated=False):
        failed = self.run_row(2, "2026-12-04", "schedule", self.base)
        failed["conclusion"] = "failure"
        jobs = self.make_jobs(failed)
        jobs[0]["conclusion"] = "failure"
        outcomes = ["success"]*9 + ["failure","skipped","skipped","success","skipped"] + ["success"]*3
        for step, outcome in zip(jobs[0]["steps"], outcomes):
            step["conclusion"] = outcome
        jobs[2].update(steps=[], conclusion="skipped")
        self.jobs[failed["id"]] = jobs
        import io, zipfile
        fixture = module("failure_fixture", "tests/soil_moisture/test_scan_failure_recording.py")
        self.policy.pop("runtime_signature")
        if repeat:
            self.policy["station_503_retry"] = g.STATION_503
        self.raw = json.dumps(self.policy)
        self.digest = hashlib.sha256(self.raw.encode()).hexdigest()
        records = fixture.failed_records(self.base, self.base, failed["id"], self.digest, "2026-12-03", True)
        records["failure-summary"] = dict(schema="scan-safe-failure-1", outcome="ACCOUNTED_STATION_HTTP_FAILURE",
            runtime_status="ACCOUNT_REJECTED", phase="ACCOUNT_PREDICATE", exception_class="NONE",
            account_refusal="RECEIPT_STATUS", acquisition_supervision="CHILD_FAILURE", raw_logs_public=False,
            build_step="failure", validation_step="skipped", metadata_step="skipped")
        if repeat:
            fixture.repeat_failure(records)
            records["failure-summary"].update(runtime_status="BUILDER_EXCEPTION", phase="BUILDER",
                                              exception_class="SIMPLE_ERROR")
        if validated:
            from pages_release_record import CERT_STEP
            jobs[0]["conclusion"] = "success"
            for step in jobs[0]["steps"]:
                step["conclusion"] = "success"
            pub = self.make_jobs(failed)[2]
            pub["conclusion"] = "failure"
            graph = pub["steps"]
            graph.insert(-2, dict(graph[-2], name=CERT_STEP))
            for n, (step, result) in enumerate(zip(graph, ["success", "failure"] + ["skipped"]*3 + ["success"]*2)):
                step.update(number=n+1, conclusion=result)
            jobs[2] = pub
            runtime = records["runtime-account"]
            runtime.update(status="BUILT_ACCOUNT_COMPLETE", phase="COMPLETE", builder_state="RETURNED",
                           account_refusal="NONE", account_predicate=True, exception_class="NONE")
            runtime["account"]["receipts"][-1]["status"] = 200  # Authorized post-grid repeat.
            records["failure-summary"].update(outcome="VALIDATED_CANDIDATE", runtime_status=runtime["status"],
                phase="COMPLETE", exception_class="NONE", account_refusal="NONE", acquisition_supervision="SUCCESS",
                build_step="success", validation_step="success", metadata_step="success")

        def package():
            raw = io.BytesIO()
            with zipfile.ZipFile(raw, "w") as archive:
                for name, record in records.items():
                    archive.writestr(name+".json", json.dumps(record))
            data = raw.getvalue()
            self.control = dict(id=991, name=f"scan-control-{failed['id']}-1", expired=False,
                                size_in_bytes=len(data), digest="sha256:"+hashlib.sha256(data).hexdigest(),
                                workflow_run=dict(id=failed["id"], head_sha=self.base, repository_id=g.REPOSITORY_ID,
                                                  head_repository_id=g.REPOSITORY_ID, head_branch="main"))
            return data
        data = package()
        original = subprocess.check_output
        def download(cmd, **kw):
            if cmd[:2] == ["gh", "api"]:
                self.assertEqual(cmd[2], f"repos/{g.REPOSITORY}/actions/artifacts/991/zip")
                return data
            return original(cmd, **kw)
        transport = patch.object(subprocess, "check_output", side_effect=download)
        transport.start()
        self.addCleanup(transport.stop)
        self.current = self.run_row(3, "2026-12-05", "schedule", self.base, active=True)
        self.history = [self.anchor, failed, self.current]
        self.assertEqual(self.admit()["status"], "ADMITTED")
        for earlier, later in (("schedule","workflow_dispatch"),("workflow_dispatch","schedule")):
            with patch.dict(failed,event=earlier),patch.dict(self.current,event=later):
                mode=dict(GITHUB_EVENT_NAME=later,SCAN_SCHEDULE=g.TRIGGERS[0] if later=="schedule" else "")
                self.assertEqual(self.admit(**mode)["status"],"ADMITTED")
                with patch.dict(self.current,created_at="2026-12-04T23:00:00Z"),self.assertRaisesRegex(g.Refused,"DAY_SPENT"):
                    self.admit(**mode)
        with patch.dict(self.current, created_at="2026-12-04T23:00:00Z"), self.assertRaisesRegex(g.Refused, "DAY_SPENT"):
            self.admit()
        refusal = "PRIOR_SPEND_OR_UNKNOWN" if repeat else "SUPERVISION"
        with patch.dict(jobs[0]["steps"][12], conclusion="failure"), self.assertRaisesRegex(g.Refused, refusal):
            self.admit()
        with patch.dict(self.control, expired=True), self.assertRaisesRegex(g.Refused, "MISSING_PRESPEND_CONTROL"):
            self.admit()
        with self.assertRaisesRegex(g.Refused, "PROVIDER_HOLD"):
            self.admit(SCAN_PROVIDER_HOLD="true")

        if validated:
            # The finalizer and successful upload remain evidence after the
            # candidate expires. A failed transaction is not a failed download.
            candidate = dict(self.control, id=992, name=f"scan-soil-moisture-candidate-{failed['id']}-1")
            def api(path):
                if path.endswith("/artifacts?per_page=100"):
                    return dict(total_count=2, artifacts=[candidate, self.control])
                return self.api(path)
            with patch.object(g, "github", side_effect=api):
                self.assertEqual(self.admit()["predecessor_commit"], self.base)
                with patch.dict(candidate, expired=True):
                    self.assertEqual(self.admit()["status"], "ADMITTED")
                with patch.dict(candidate, name="other"), self.assertRaises(g.Refused):
                    self.admit()
            with patch.dict(graph[1], conclusion="success"), patch.dict(graph[2], conclusion="failure"):
                self.assertEqual(self.admit()["status"], "ADMITTED")
            for step in (graph[3], graph[4], jobs[0]["steps"][10], jobs[0]["steps"][13]):
                with patch.dict(step, conclusion="failure"), self.assertRaises(g.Refused):
                    self.admit()
            with patch.dict(self.control, digest="sha256:"+"a"*64), self.assertRaisesRegex(g.Refused, "CHANGED"):
                self.admit()
            for obj, change in ((runtime["account"], dict(fatal="HOLD")), (runtime, dict(account_predicate=False)),
                                (records["failure-summary"], dict(validation_step="failure")),
                                (records["campaign-reservation"], dict(attempt=2))):
                with patch.dict(obj, change), self.assertRaises(g.Refused):
                    data = package()
                    self.admit()
        if repeat:
            last = records["runtime-account"]["account"]["receipts"][-1]
            for changed in (dict(state="UNKNOWN"),dict(headers_verified=False),dict(status=429)):
                with patch.dict(last,changed), self.assertRaises(g.Refused):
                    data = package()
                    self.admit()
            return

        # Before the accounting change, the finalizer failed too. A manual
        # history entry must still prove its original authority after rebind.
        failed["event"] = "workflow_dispatch"
        jobs[0]["steps"][12]["conclusion"] = "failure"
        records["failure-summary"]["outcome"] = "ACCOUNT_REJECTED"
        data = package()
        supervisor = self.root / "scripts/run_scan_operational.py"
        supervisor.parent.mkdir(exist_ok=True)
        supervisor.write_text("# revised finalizer")
        reviewed = self.commit("New supervisor")
        prior = dict(reviewed_source=self.base, generation=self.base, policy_sha256=self.digest)
        def replay():
            return g.verify_standing_history(self.root, failed, reviewed, self.source, prior,
                                             policy_digest="d"*64, predecessor_commit=self.base)
        self.assertEqual(replay(), dt.date(2026,12,4))
        with patch.dict(prior, policy_sha256="e"*64), self.assertRaisesRegex(g.Refused, "UNBOUND_FAILED_APPROVAL"):
            replay()
        records["runtime-account"]["account"]["fatal"] = "PRESENT"
        data = package()
        with self.assertRaisesRegex(g.Refused, "PROVIDER_OR_TRANSPORT_STOP"):
            replay()

    def test_shared_queue_requires_exact_peer_and_excludes_running_preparation(self):
        workflow=398301342
        path=g.PEERS[workflow]
        blob="a"*40
        reviewed="e"*40
        peer=self.run_row(7,"2026-12-05","schedule",self.base,active=True)
        peer.update(workflow_id=workflow,path=path)
        url=f"actions/workflows/{workflow}/runs?per_page=100&status=in_progress"
        self.states[url]=[peer]
        self.jobs[peer["id"]]=self.make_jobs(peer)
        prep=self.jobs[peer["id"]][0]
        prep.update(status="in_progress",conclusion=None)
        with patch.object(g,"git_text",return_value=blob):
            with self.assertRaisesRegex(g.Refused,"BUSY_OR_UNKNOWN"): g.shared_provider_available(self.root, reviewed)
            prep["status"]="queued"
            g.shared_provider_available(self.root, reviewed)
        original=(pathlib.Path(g.__file__).resolve().parents[1]/path).read_text()
        renamed=original.replace('      - name: Record publisher job start','      - name: Record publication clock')
        self.assertNotEqual(original,renamed)
        with patch.object(g,"git_text",side_effect=lambda *args:original if args[-1].startswith(reviewed) else renamed):
            g.shared_provider_available(self.root, reviewed)
        changed_lock=original.replace('group: nrcs-provider-preparation','group: another-preparation')
        with patch.object(g,"git_text",side_effect=lambda *args:original if args[-1].startswith(reviewed) else changed_lock):
            with self.assertRaisesRegex(g.Refused,"UNKNOWN_PROVIDER_CONTENDER"): g.shared_provider_available(self.root, reviewed)

    def test_refuse_incomplete_recent_page(self):
        rows=[dict(id=i,run_number=i) for i in range(100)]
        self.assertEqual(g.recent_rows(dict(total_count=900,workflow_runs=rows)),rows)
        for invalid in (rows[:-1],rows[:-1]+[rows[0]]):
            with self.assertRaises(g.Refused): g.recent_rows(dict(total_count=900,workflow_runs=invalid))


if __name__=='__main__':unittest.main()
