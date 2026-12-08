"""Finite successor admission against local Git, synthetic products and saved run metadata."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_snotel_snapshot import build, fixture
import soil_network_workflow as w
import snotel_first_run as f


class SuccessorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name).resolve()
        self.git('init','-q')
        self.git('config','user.name','Fixture')
        self.git('config','user.email','fixture@example.invalid')
        self.git('remote','add','origin','https://github.com/'+f.REPO+'.git')
        groups, caps = fixture(end='2026-10-01')
        self.files = build(groups, caps)
        self.parent = self.commit_product(self.files)
        self.source = self.parent
        self.gen = json.loads(self.files[w.ss.PATHS[1]])['generation']
        self.policy = dict(version='snotel-successor-1', reviewed_head=self.source, event='workflow_dispatch',
            predecessor_commit=self.parent, predecessor_generation=self.gen, predecessor_run_id=f.ACCOUNTED_R9,
            first_run=3, first_start_utc='2026-10-03T18:11:00Z', first_cutoff='2026-10-02', slots=1,
            catalog_sha256='c'*64, roster_sha256='d'*64, limits=dict(f.LIMITS), python_version='3.12.x')
        self.env = dict(GITHUB_ACTIONS='true',GITHUB_REPOSITORY=f.REPO,GITHUB_REPOSITORY_ID='1247282299',
            GITHUB_REF='refs/heads/main',GITHUB_REF_TYPE='branch',GITHUB_WORKFLOW_REF=f.REPO+'/'+f.WORKFLOW+'@refs/heads/main',
            GITHUB_SHA=self.source,GITHUB_WORKFLOW_SHA=self.source,GITHUB_EVENT_NAME='workflow_dispatch',
            GITHUB_RUN_ATTEMPT='1',GITHUB_RUN_ID='900003',GITHUB_RUN_NUMBER='3',BOOTSTRAP='false',
            ACQUIRE='true',PUBLISH='true',RELEASE_APPROVED='true',PROVIDER_HOLD='false',
            CATALOG_PIN='c'*64,ROSTER_PIN='d'*64,WINDOW_END='2026-10-03T21:11:00Z',SCHEDULE=f.DAILY_CRON)
        self.clock=f.utc('2026-10-03T18:12:00Z')
        self.anchor=self.run_row(f.ACCOUNTED_R9,2,'workflow_dispatch','2026-10-02T18:12:00Z','completed','failure')
        self.runs=[self.anchor,self.run_row(900003,3,'workflow_dispatch','2026-10-03T18:11:30Z','in_progress',None)]
        self.active=[];self.ack=True;self.missing=False
        self.bind(self.gen, '2026-10-02')

    def git(self,*args):
        return subprocess.check_output(['git','--no-optional-locks',*args],cwd=self.repo,text=True,stderr=subprocess.DEVNULL).strip()

    def commit_product(self, files):
        for name, data in files.items():
            p=self.repo/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
        self.git('add','docs');self.git('commit','-qm','Fixture product')
        return self.git('rev-parse','HEAD')

    def run_row(self,identity,number,event,created,status,conclusion):
        return dict(id=identity,run_number=number,run_attempt=1,workflow_id=f.OPERATING_WORKFLOW_ID,
                    head_branch='main',head_sha=self.source,event=event,created_at=created,status=status,conclusion=conclusion)

    def bind(self, generation, cutoff):
        raw=json.dumps(self.policy,sort_keys=True,separators=(',',':'))
        digest=hashlib.sha256(raw.encode()).hexdigest()
        self.env['NRCS_CLEARANCE']='/'.join([self.policy['event'],digest,self.env['GITHUB_RUN_NUMBER'],cutoff,generation,
            self.clock.strftime('%Y-%m-%dT%H:%M:%SZ'),self.clock.strftime('%Y-%m-%dT21:11:00Z')])
        self.env['SNOTEL_JOB_STARTED']=str(int(self.clock.timestamp())-60)
        return raw

    def get(self, path):
        if path=='git/ref/heads/main':return {'object':{'sha':self.source}}
        if path==f"actions/runs/{self.anchor['id']}":return self.anchor
        if path == f'actions/workflows/{f.OPERATING_WORKFLOW_ID}':
            return {'state':'active'}
        if '/runs?per_page=100&status=' in path:
            workflow = int(path.split('/')[2])
            state = path.split('status=')[1]
            rows = [r for r in self.active if r['workflow_id'] == workflow and r['status'] == state]
            return {'total_count':len(rows),'workflow_runs':rows}
        if path.startswith(f'actions/workflows/{f.OPERATING_WORKFLOW_ID}/runs?'):
            return {'total_count':len(self.runs)+int(self.missing),'workflow_runs':self.runs}
        if path.startswith('actions/runs?status='):
            return {'total_count':len(self.active),'workflow_runs':self.active}
        if '/jobs?' in path:
            return {'total_count':1,'jobs':[dict(id=812,name='publish-to-main',run_attempt=1,conclusion='success',
                steps=[dict(name='Authenticate committed delivery independently',conclusion='success' if self.ack else 'skipped')])]}
        self.fail('Unexpected GitHub read')

    def admit(self, phase='prepare', raw=None):
        with (patch.object(f.platform,'system',return_value='Linux'),
              patch.object(f.platform,'freedesktop_os_release',return_value={'ID':'ubuntu','VERSION_ID':'24.04'}),
              patch.object(f.platform,'python_version',return_value='3.12.3'),
              patch.object(sys,'version_info',(3,12,3))):
            return f.admit_successor(self.env,phase,json.dumps(self.policy,sort_keys=True,separators=(',',':')) if raw is None else raw,
                                     w.SnotelGitReader(self.repo),self.get,lambda:self.clock)

    def term_fixture(self):
        # The prior generation is an actual local Git publication descended from
        # a distinct source event. Give it a reproducible publication clock.
        import os
        self.git('checkout','-q','--orphan','term-fixture')
        self.git('rm','-qr','--cached','.')
        wf=self.repo/f.WORKFLOW
        wf.parent.mkdir(parents=True,exist_ok=True)
        wf.write_text('reviewed fixture workflow')
        self.git('add',f.WORKFLOW)
        self.git('commit','-qm','Source event')
        event=self.git('rev-parse','HEAD')
        with patch.dict(os.environ,GIT_COMMITTER_DATE='2026-10-02T20:05:00Z'):
            self.parent=self.commit_product(self.files)
        self.source=self.parent
        self.policy.update(version=f.TERM_VERSION,event='schedule',reviewed_head=self.source,
            predecessor_commit=self.parent,predecessor_run_id=900002,slots=4,python_version='3.12.3',
            daily_release_utc='06:00')
        self.policy.pop('first_run')
        self.clock=f.utc('2026-10-06T01:42:28Z')
        self.env.update(GITHUB_SHA=self.source,GITHUB_WORKFLOW_SHA=self.source,GITHUB_EVENT_NAME='schedule',
                        GITHUB_RUN_NUMBER='5',GITHUB_RUN_ID='900005',SNOTEL_JOB_STARTED=str(int(self.clock.timestamp())-3))
        self.anchor=self.run_row(900002,2,'workflow_dispatch','2026-10-02T18:12:00Z','completed','success')
        self.anchor['head_sha']=event
        self.runs=[self.anchor,self.run_row(900003,3,'schedule','2026-10-04T01:42:28Z','completed','skipped'),
                   self.run_row(900004,4,'schedule','2026-10-05T01:26:20Z','completed','skipped'),
                   self.run_row(900005,5,'schedule','2026-10-06T01:42:27Z','in_progress',None)]
        self.raw=json.dumps(self.policy,sort_keys=True,separators=(',',':'))
        self.env['NRCS_CLEARANCE']='schedule/term/'+hashlib.sha256(self.raw.encode()).hexdigest()
        prep=['Set up job','Validate explicit modes','Check out exact source event',
              'Qualify this runner offline before provider admission',f.TERM_STEP,f.BUILD_STEP,f.UPLOAD_STEP,
              'Post Check out exact source event','Complete job']
        pub=['Set up job','Record publisher job start','Check out candidate source event','Download closed candidate',
             'Check finite publication admission','Publish through the unchanged shared owner',
             'Authenticate committed delivery independently','Post Check out candidate source event','Complete job']
        def steps(names):
            return [dict(name=name,number=i+1,status='completed',conclusion='success',
                         started_at='2026-10-02T20:04:59Z',completed_at='2026-10-02T20:05:01Z')
                    for i,name in enumerate(names)]
        self.proofs={}
        for row in self.runs[:-1]:
            ok=row is self.anchor
            js=[dict(id=row['id']*10+i,name=name,run_id=row['id'],run_attempt=1,status='completed',
                     head_sha=row['head_sha'],head_branch='main',conclusion=row['conclusion'],
                     steps=steps(names) if ok else [])
                for i,(name,names) in enumerate([('prepare-candidate',prep),('publish-to-main',pub)])]
            if ok:js[0]['steps'][4]['conclusion']='skipped'
            self.proofs[row['id']]=dict(total_count=2,jobs=js)
        self.refusal_steps=steps(prep)
        for step,result in zip(self.refusal_steps[4:],['failure','skipped','skipped','success','success']):
            step['conclusion']=result
        initial_get=self.get
        def get(path):
            if '/jobs?' in path:return self.proofs[int(path.split('/')[2])]
            if path == 'actions/runs/900003':return self.runs[1]
            return initial_get(path)
        self.get=get

    def test_term_late_arrival_and_no_spend_bridge(self):
        from datetime import timedelta
        self.term_fixture()
        grant=self.admit()
        self.assertEqual((grant['cutoff'],grant['window_end'],grant['prior']['generation']),
                         ('2026-10-04','2026-10-06T06:00:00Z',self.gen))
        self.assertEqual(self.admit('publish'),grant)
        record=self.repo/'term.json'
        f.write(record,dict(grant=grant,run=self.env['GITHUB_RUN_ID'],admitted_at=self.clock.timestamp()))
        self.assertEqual(f.consume_term_admission(self.env,self.raw,record,self.clock),grant)
        for delta in (61,-1):
            with self.assertRaises(ValueError):f.consume_term_admission(self.env,self.raw,record,self.clock+timedelta(seconds=delta))
        for changes in ({'GITHUB_RUN_ID':'1'},{'NRCS_CLEARANCE':''},{'PROVIDER_HOLD':'true'}):
            with patch.dict(self.env,changes),self.assertRaises(ValueError):
                f.consume_term_admission(self.env,self.raw,record,self.clock)
        with patch.dict(self.runs[2],created_at=self.runs[-1]['created_at']),self.assertRaisesRegex(ValueError,'Duplicate'):
            self.admit()
        row=self.runs[2];prep=self.proofs[row['id']]['jobs'][0]
        row['conclusion']=prep['conclusion']='failure';prep['steps']=self.refusal_steps
        self.assertEqual(self.admit(),grant)
        for changes in ({'conclusion':'success'},{'conclusion':'cancelled'},{'status':'in_progress'}):
            with patch.dict(prep['steps'][5],changes),self.assertRaises(ValueError):self.admit()
        self.proofs[row['id']]['jobs'].pop()
        with self.assertRaises(ValueError):self.admit()

    def test_term_closed_ambiguous_or_duplicate(self):
        self.term_fixture()
        for changes in ({'NRCS_CLEARANCE':''},{'PROVIDER_HOLD':'true'},{'GITHUB_RUN_ATTEMPT':'2'},
                        {'GITHUB_RUN_NUMBER':'6'}):
            with patch.dict(self.env,changes),self.assertRaises(ValueError):self.admit()
        for when in ('2026-10-06T04:31:00Z','2026-10-06T07:00:00Z','2026-10-09T01:00:00Z'):
            with patch.object(self,'clock',f.utc(when)),self.assertRaises(ValueError):self.admit()
        for changes in ({'run_attempt':2},{'status':'in_progress'},{'conclusion':'failure'},
                        {'event':'workflow_dispatch'},{'run_number':3}):
            with patch.dict(self.runs[2],changes),self.assertRaises(ValueError):self.admit()
        for changes in ({'created_at':'2026-10-05T01:42:28Z'},{'head_sha':'f'*40}):
            with patch.dict(self.runs[-1],changes),self.assertRaises(ValueError):self.admit()
        self.missing=True
        with self.assertRaises(ValueError):self.admit()
        self.missing=False
        for key,val in [('predecessor_generation','f'*64),('predecessor_run_id',900003),('reviewed_head','f'*40),
                        ('predecessor_commit',self.anchor['head_sha']),('daily_release_utc','09:00')]:
            with patch.dict(self.policy,{key:val}):
                raw=json.dumps(self.policy,sort_keys=True,separators=(',',':'))
                with patch.dict(self.env,NRCS_CLEARANCE='schedule/term/'+hashlib.sha256(raw.encode()).hexdigest()):
                    with self.assertRaises(ValueError):self.admit()
        self.active=[dict(id=1,workflow_id=288862661,status='queued',event='push',head_sha=self.source,run_attempt=1)]
        self.proofs[1] = dict(total_count=0,jobs=[])
        with self.assertRaisesRegex(ValueError,'Unknown peer jobs'):self.admit()
        self.active=[]
        self.proofs[self.anchor['id']]['jobs'][1]['steps'].pop()
        with self.assertRaisesRegex(ValueError,'Incomplete acknowledged'):self.admit()

    def test_term_delivery_after_gap_and_source_drift(self):
        import os
        self.term_fixture()
        grant=self.admit()
        groups,caps=fixture(end=grant['cutoff'])
        child=build(groups,caps,end=grant['cutoff'],prior=self.files)
        prior=self.runs[-1];prior.update(status='completed',conclusion='success')
        with patch.dict(os.environ,GIT_COMMITTER_DATE='2026-10-06T01:55:00Z'):
            self.source=self.commit_product(child)
        import copy
        js=copy.deepcopy(self.proofs[self.anchor['id']])
        for j in js['jobs']:
            j.update(run_id=prior['id'],head_sha=prior['head_sha'])
            for s in j['steps']:
                s.update(conclusion='success',started_at='2026-10-06T01:54:59Z',completed_at='2026-10-06T01:55:01Z')
        self.proofs[prior['id']]=js
        self.clock=f.utc('2026-10-07T01:40:00Z')
        cur=self.run_row(900006,6,'schedule','2026-10-07T01:39:00Z','in_progress',None)
        self.runs.append(cur);self.env.update(GITHUB_SHA=self.source,GITHUB_WORKFLOW_SHA=self.source,
            GITHUB_RUN_NUMBER='6',GITHUB_RUN_ID='900006',SNOTEL_JOB_STARTED=str(int(self.clock.timestamp())-2))
        self.assertEqual(self.admit()['prior']['generation'],json.loads(child[w.ss.PATHS[1]])['generation'])
        publish=js['jobs'][1]['steps'][5]
        with patch.dict(publish,started_at='2026-10-06T01:55:01Z'),self.assertRaises(ValueError):self.admit()
        with patch.dict(prior,created_at=cur['created_at']),self.assertRaises(ValueError):self.admit()
        (self.repo/f.WORKFLOW).write_text('changed workflow')
        self.git('add',f.WORKFLOW);self.git('commit','-qm','Changed admission source')
        self.source=self.git('rev-parse','HEAD');cur['head_sha']=self.source
        self.env.update(GITHUB_SHA=self.source,GITHUB_WORKFLOW_SHA=self.source)
        with self.assertRaises(ValueError):self.admit()

    def test_day28_term_after_missed_dates_and_expiry(self):
        from datetime import timedelta
        self.term_fixture()
        self.policy['slots'] = 28
        last = f.utc(self.policy['first_start_utc']) + timedelta(days=27, hours=5)
        self.clock = last
        self.runs[-1]['created_at'] = last.strftime('%Y-%m-%dT%H:%M:%SZ')
        self.env['SNOTEL_JOB_STARTED'] = str(int(last.timestamp()))
        self.raw = json.dumps(self.policy, sort_keys=True,separators=(',',':'))
        self.env['NRCS_CLEARANCE'] = 'schedule/term/' + hashlib.sha256(self.raw.encode()).hexdigest()
        self.assertEqual(self.admit()['cutoff'], '2026-10-29')
        with patch.object(self,'clock',last+timedelta(days=1)),self.assertRaises(ValueError):
            self.admit()
        with patch.dict(self.policy,slots=29),self.assertRaises(ValueError):
            f.slot(self.policy,self.env,last)
        with self.assertRaisesRegex(ValueError,'revoked'):
            f.require_enabled(lambda _: {'state':'disabled_manually'})

    def standing_fixture(self):
        self.term_fixture()
        self.policy.update(version=f.STANDING, first_start_utc='2026-10-03T13:37:00Z')
        del self.policy['slots']
        self.raw=json.dumps(self.policy,sort_keys=True,separators=(',',':'))
        self.digest=hashlib.sha256(self.raw.encode()).hexdigest()
        self.env.update(NRCS_CLEARANCE='schedule/standing/'+self.digest,SCHEDULE=f.BACKUP_CRON)

    def test_standing_button_uses_authenticated_slot_and_rejects_overrides(self):
        self.standing_fixture()
        expected = self.admit()
        with (patch.dict(self.env,GITHUB_EVENT_NAME='workflow_dispatch',SCHEDULE='',WINDOW_END=''),
              patch.dict(self.runs[-1],event='workflow_dispatch')):
            self.assertEqual(self.admit(), expected)
            with patch.dict(self.env,WINDOW_END='2026-10-05T15:00:00Z'),self.assertRaises(ValueError):
                self.admit()
            with patch.dict(self.env,NRCS_CLEARANCE=''),self.assertRaises(ValueError):
                self.admit()

    def test_standing_late_missed_and_same_day_zero_spend(self):
        from datetime import timedelta
        self.standing_fixture()
        self.clock+=timedelta(days=75)
        self.env['SNOTEL_JOB_STARTED']=str(int(self.clock.timestamp())-3)
        self.runs[-1]['created_at']=self.clock.strftime('%Y-%m-%dT%H:%M:%SZ')
        row=self.runs[-2]
        row.update(conclusion='failure',created_at=(self.clock-timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M:%SZ'))
        prep=self.proofs[row['id']]['jobs'][0]
        prep.update(conclusion='failure',steps=self.refusal_steps)
        self.assertEqual(self.admit()['cutoff'], '2026-12-18')
        with patch.dict(prep['steps'][5],conclusion='cancelled'),self.assertRaisesRegex(ValueError,'Ambiguous'):
            self.admit()
        with patch.dict(self.env,NRCS_CLEARANCE=''),self.assertRaisesRegex(ValueError,'revoked'):
            self.admit()
        self.runs.append(dict(self.runs[-1],id=900006,run_number=6))
        with self.assertRaisesRegex(ValueError,'Superseded'):self.admit()

    def test_public_receipt_uses_only_reviewed_fields(self):
        result=dict(candidate_ready=True,attempts=2,consumed_body_bytes=7,observed_prefix_bytes=7,
                    station='private identity',raw_headers='private headers',
                    terminal_transfers=[[200,5,True,'valid',None],[200,2,True,'valid_empty',None]])
        grant=dict(source_sha='a'*40,policy_sha256='b'*64,cutoff='2026-12-06')
        receipt=f.terminal_record(result,grant,99)
        self.assertEqual((receipt['outcome'],receipt['bytes'],receipt['observed']),('ready',7,7))
        self.assertNotIn('private',json.dumps(receipt))
        result['terminal_transfers'].reverse()
        self.assertEqual(f.terminal_record(result,grant,99),receipt)
        result.update(candidate_ready=False,consumed_body_bytes=None,
                      terminal_transfers=[[200,2,True,'valid_empty',None],[None,None,False,'incomplete',None]])
        unknown=f.terminal_record(result,grant,99)
        self.assertEqual((unknown['outcome'],unknown['bytes'],unknown['observed']),('held',None,7))
        result['terminal_transfers'].reverse()
        with self.assertRaisesRegex(ValueError,'stopping outcome'):f.terminal_record(result,grant,99)
        result['terminal_transfers'].reverse()
        result['terminal_transfers'][1][3]='secret text'
        with self.assertRaises(ValueError):f.terminal_record(result,grant,99)

    def test_historical_charge_preserves_original_spending_and_prefers_native_evidence(self):
        self.standing_fixture()
        run=dict(self.runs[-2],event='workflow_dispatch',conclusion='failure')
        prep,pub=self.proofs[run['id']]['jobs']
        prep.update(conclusion='failure',steps=[dict(s) for s in self.refusal_steps])
        prep['steps'][4]['conclusion']='success'
        prep['steps'][5]['conclusion']='failure'
        reported=dict(status='HELD',failure_phase='station_capture_validation',supervision_reason=None,
                      child_exit=2,candidate_ready=False,synthetic=False,attempts=2,
                      consumed_body_bytes=123,completed_stations=1)
        log=b'2026-10-05T01:32:00Z '+json.dumps(reported).encode()+b'\n'
        sha=lambda data: hashlib.sha256(data).hexdigest()
        original=dict(run,repository={'full_name':f.REPO},path=f.WORKFLOW)
        incident=dict(policy_sha256=self.digest,original_log_sha256=sha(log),
                      disposition='SPENT_UNRESOLVED_PROVIDER_DIRECTIVE',reported=reported,budget_day='2026-10-04')
        witnesses={name:json.dumps(obj) for name,obj in [
            ('run.json',original),('jobs.json',self.proofs[run['id']]),
            ('artifacts.json',dict(total_count=0,artifacts=[])),('INCIDENT.json',incident)]}
        hashes={name:sha(raw.encode()) for name,raw in witnesses.items()}
        hashes['job.log']=sha(log)
        record=dict(scope='offline_single_incident',residual_uncertainty='accepted_for_proposal_only',
                    directive='UNKNOWN',directive_expiry=None,spent_day='2026-10-04',source=run['head_sha'],
                    job=prep['id'],run=run['id'],number=run['run_number'],attempt=1,repository=f.REPO,
                    workflow=f.WORKFLOW,workflow_id=run['workflow_id'],incumbent_policy_sha256=self.digest,
                    charged_attempts=2,measured_bytes=123,validated_stations=1,witnesses=hashes)
        def charge(now,body=log):
            return f.historical_charge(dict(witnesses=witnesses),record,run,prep,pub,body,f.utc(now))
        self.assertEqual(str(charge('2026-10-05T19:00:00Z')),'2026-10-04')
        with self.assertRaisesRegex(ValueError,'budget day spent'):charge('2026-10-05T01:55:00Z')
        with patch.dict(record,measured_bytes=0),self.assertRaises(ValueError):charge('2026-10-05T19:00:00Z')
        with patch.dict(record,directive_expiry=1),self.assertRaises(ValueError):charge('2026-10-05T19:00:00Z')
        terminal=log+b'2026-10-05T01:32:00Z '+f.TERMINAL.encode()+b'{}'
        incident['original_log_sha256']=hashes['job.log']=sha(terminal)
        witnesses['INCIDENT.json']=json.dumps(incident)
        hashes['INCIDENT.json']=sha(witnesses['INCIDENT.json'].encode())
        with self.assertRaisesRegex(ValueError,'Native terminal evidence'):
            charge('2026-10-05T19:00:00Z',terminal)

    def test_disposition_needs_live_provider_hold_and_digest_bound_clearance(self):
        digest='a'*64
        values={'SCAN_PROVIDER_HOLD':'false','SNOTEL_SMS_NRCS_CLEARANCE':'schedule/standing/'+digest}
        def get(path):
            name=path.removeprefix('actions/variables/')
            return {'name':name,'value':values.get(name)}
        f.check_current_disposition_controls(get,digest)
        for name,value in [('SCAN_PROVIDER_HOLD','true'),('SCAN_PROVIDER_HOLD',None),
                           ('SNOTEL_SMS_NRCS_CLEARANCE','schedule/standing/'+'b'*64),
                           ('SNOTEL_SMS_NRCS_CLEARANCE',None)]:
            with patch.dict(values,{name:value}), self.assertRaises(ValueError):
                f.check_current_disposition_controls(get,digest)
        def denied(path):
            raise f.GitHubReadError(path,'http',1,1,403)
        with self.assertRaises(f.GitHubReadError):f.check_current_disposition_controls(denied,digest)

    def test_disposition_grant_cannot_refresh_age_at_consumption(self):
        self.standing_fixture()
        grant=self.admit()
        text='{}'
        bundle=dict(record=text,digest=hashlib.sha256(text.encode()).hexdigest(),witnesses={})
        raw=json.dumps(dict(self.policy,historical_disposition=bundle),separators=(',',':'))
        digest=hashlib.sha256(raw.encode()).hexdigest()
        self.env['NRCS_CLEARANCE']='schedule/standing/'+digest
        path=self.repo/'private-receipt.json'
        for seconds,valid in [(0,True),(60,True),(61,False),(-1,False)]:
            adjusted=dict(grant,policy_sha256=digest,checks_started_at=self.clock.timestamp()-seconds)
            path.write_text(json.dumps(dict(grant=adjusted,run=self.env['GITHUB_RUN_ID'],
                                            admitted_at=self.clock.timestamp())))
            if valid:
                self.assertEqual(f.consume_term_admission(self.env,raw,path,self.clock),adjusted)
            else:
                with self.assertRaisesRegex(ValueError,'Expired or missing disposition checks'):
                    f.consume_term_admission(self.env,raw,path,self.clock)

    def test_terminal_failure_spends_original_day_for_both_triggers(self):
        self.standing_fixture()
        prior=self.runs[-2]
        prior['conclusion']='failure'
        prep=self.proofs[prior['id']]['jobs'][0]
        prep.update(conclusion='failure',steps=[dict(s) for s in self.refusal_steps])
        prep['steps'][4]['conclusion']='success'
        prep['steps'][5]['conclusion']='failure'
        record=dict(run=prior['id'],attempt=1,source=self.source,policy=self.digest,
                    cutoff='2026-10-03',outcome='held',bytes=13,observed=13,
                    rows=[[200,8,True,'numeric_bounds',None],[503,5,True,'http_failure',None]])
        get=self.get
        def native(path):
            if path == f"actions/jobs/{prep['id']}/logs":
                return b'2026-10-05T01:30:00Z '+f.TERMINAL.encode()+json.dumps(record).encode()
            if path == f"actions/runs/{prior['id']}/artifacts?per_page=100":
                return dict(artifacts=[],total_count=0)
            return get(path)
        self.get=native
        for event,cron in [('schedule',f.BACKUP_CRON),('workflow_dispatch','')]:
            with patch.dict(self.env,GITHUB_EVENT_NAME=event,SCHEDULE=cron,WINDOW_END=''), patch.dict(self.runs[-1],event=event):
                for historical_event in ('schedule','workflow_dispatch'):
                    with patch.dict(prior,event=historical_event):
                        self.assertEqual(self.admit()['cutoff'],'2026-10-04')
        with patch.dict(prior,created_at='2026-10-05T17:30:00Z'),self.assertRaisesRegex(ValueError,'budget day spent'):
            self.admit()
        for changes in (dict(bytes=14),dict(policy='0'*64),dict(source='0'*40),dict(attempt=True),
                        dict(rows=[[503,None,False,'incomplete',None]],bytes=None),
                        dict(rows=[[429,13,True,'provider_hold',None]]),
                        dict(rows=[[503,13,True,'unknown_directive',None]]),
                        dict(rows=[[503,13,True,'retry_after',int(self.clock.timestamp())+100]]),
                        dict(rows=[[200,13,True,'private response or station identifier',None]])):
            with patch.dict(record,changes), self.assertRaises(ValueError):self.admit()
        with patch.dict(record,rows=[[429,13,True,'retry_after',1]]):
            self.assertEqual(self.admit()['cutoff'],'2026-10-04')

    def test_standing_reviewed_zero_spend_after_source_rebind(self):
        self.standing_fixture()
        old = self.source
        changed = self.repo/'scripts/soil_network_workflow.py'
        changed.parent.mkdir(exist_ok=True)
        changed.write_text('# fixture source correction')
        self.git('add', 'scripts')
        self.git('commit', '-qm', 'Fixture corrected source')
        self.source = self.git('rev-parse','HEAD')
        self.env.update(GITHUB_SHA=self.source, GITHUB_WORKFLOW_SHA=self.source)
        self.runs[-1]['head_sha'] = self.source
        self.policy.update(reviewed_head=self.source, first_start_utc='2026-10-05T13:37:00Z', first_cutoff='2026-10-04')
        prior = self.runs[-2]
        prior['conclusion'] = 'failure'
        prep = self.proofs[prior['id']]['jobs'][0]
        prep.update(conclusion='failure', steps=[dict(step) for step in self.refusal_steps])
        prep['steps'][4]['conclusion'] = 'success'
        prep['steps'][5]['conclusion'] = 'failure'
        summary = dict(status='HELD', child_exit=2, supervision_reason=None, candidate_ready=False,
                       synthetic=False, failure_phase='station_acquisition', error_type='ValueError',
                       attempts=0, consumed_body_bytes=0, completed_stations=0)
        def report(row):
            return b'2026-10-05T01:30:00Z ' + json.dumps(row).encode() + b'\n'
        original = report(summary)
        evidence = dict(run_id=prior['id'], job_id=prep['id'], source_sha=old,
                        log_sha256=hashlib.sha256(original).hexdigest())
        self.policy['reviewed_zero_spend'] = evidence
        artifacts = {'total_count':0, 'artifacts':[]}
        get = self.get
        def native(path):
            if path == f"actions/jobs/{prep['id']}/logs":return log
            if path == f"actions/runs/{prior['id']}/artifacts?per_page=100":return artifacts
            return get(path)
        self.get = native
        def admit():
            raw = json.dumps(self.policy,sort_keys=True,separators=(',',':'))
            self.env['NRCS_CLEARANCE'] = 'schedule/standing/'+hashlib.sha256(raw.encode()).hexdigest()
            return self.admit(raw=raw)
        log = original
        self.assertEqual(admit()['cutoff'],'2026-10-04')
        for field,value in [('source_sha',self.source),('run_id',123),('job_id',123),('log_sha256','0'*64)]:
            with patch.dict(evidence,{field:value}), self.assertRaises(ValueError):admit()
        for changes in ({'attempts':1},{'attempts':False},{'consumed_body_bytes':None},
                        {'completed_stations':1},{'supervision_reason':'timeout'},{'candidate_ready':True}):
            log = report(dict(summary,**changes))
            with patch.dict(evidence,log_sha256=hashlib.sha256(log).hexdigest()), self.assertRaises(ValueError):admit()
        for log in (b'', original+original):
            with patch.dict(evidence,log_sha256=hashlib.sha256(log).hexdigest()), self.assertRaises(ValueError):admit()
        log = original
        with patch.dict(artifacts,total_count=1,artifacts=[{'id':123}]), self.assertRaises(ValueError):admit()
        with patch.dict(prep['steps'][6],conclusion='success'), self.assertRaises(ValueError):admit()
        with patch.dict(prior,run_attempt=2), self.assertRaises(ValueError):admit()
        with patch.dict(prior,created_at='2026-10-05T14:30:00Z'), self.assertRaises(ValueError):admit()

    def test_prior_gate_source_requires_exact_pre_acquisition_failure(self):
        self.check_prior_refusal('prior_gate_source', 4)

    def test_prior_qualification_source_requires_exact_provider_free_failure(self):
        self.check_prior_refusal('prior_qualification_source', 3)

    def check_prior_refusal(self, field, failed):
        self.standing_fixture()
        old = self.source
        prior = self.runs[-2]
        prior['conclusion'] = 'failure'
        prep, pub = self.proofs[prior['id']]['jobs']
        steps = [dict(step) for step in self.refusal_steps]
        for step, conclusion in zip(steps, ['success']*failed + ['failure'] + ['skipped']*(6-failed) + ['success']*2):
            step['conclusion'] = conclusion
        prep.update(conclusion='failure', steps=steps)
        initial_get = self.get
        artifacts = dict(total_count=0, artifacts=[])
        def get(path):
            if path == f"actions/runs/{prior['id']}/artifacts?per_page=100":
                return artifacts
            return initial_get(path)
        self.get = get
        guard = self.repo/'scripts/snotel_first_run.py'
        guard.parent.mkdir(exist_ok=True)
        guard.write_text('# changed gate diagnostics')
        self.git('add', '--', 'scripts/snotel_first_run.py')
        self.git('commit', '-qm', 'Updated gate')
        self.source = self.git('rev-parse','HEAD')
        self.runs[-1]['head_sha'] = self.source
        self.env.update(GITHUB_SHA=self.source, GITHUB_WORKFLOW_SHA=self.source)
        self.policy['reviewed_head'] = self.source
        def admit():
            raw = json.dumps(self.policy,sort_keys=True,separators=(',',':'))
            self.env['NRCS_CLEARANCE'] = 'schedule/standing/'+hashlib.sha256(raw.encode()).hexdigest()
            return self.admit(raw=raw)

        with self.assertRaisesRegex(ValueError, 'Git object lookup'):
            admit()
        self.policy[field] = old
        self.assertEqual(admit()['cutoff'], '2026-10-04')
        if field == 'prior_gate_source':
            with patch.dict(self.policy, {field:[self.source,old]}):
                self.assertEqual(admit()['cutoff'],'2026-10-04')
            for pins in ([], [old,old], [self.source], [old,False]):
                with self.subTest(pins=pins), patch.dict(self.policy,{field:pins}), self.assertRaises(ValueError):
                    admit()
        for value in ('invalid', self.source):
            with patch.dict(self.policy,{field:value}),self.assertRaises(ValueError):
                admit()
        with patch.dict(artifacts,total_count=1,artifacts=[{'id':1}]),self.assertRaisesRegex(ValueError,'prior gate artifacts'):
            admit()
        with patch.dict(steps[failed],conclusion='cancelled'),self.assertRaises(ValueError):
            admit()
        with patch.dict(steps[5],conclusion='failure'),self.assertRaises(ValueError):
            admit()
        with patch.dict(pub,conclusion='success'),self.assertRaises(ValueError):
            admit()

    def test_github_read_refusal_identifies_route_without_body(self):
        reply = subprocess.CompletedProcess([], 0, b'403\n', b'private error')
        with patch.object(f.subprocess, 'run', return_value=reply) as transport:
            try:
                f.require_enabled(lambda path: f.get_github(path, 'fixture-token'))
            except f.GitHubReadError as exc:
                detail = f.scheduled_refusal(exc)
            else:
                self.fail('denied operation admitted')
        self.assertRegex(detail.pop('gate_site'), r'^require_enabled:[0-9]+$')
        self.assertEqual(detail, dict(github_operation=f'actions/workflows/{f.OPERATING_WORKFLOW_ID}',
                github_read='http', github_http=403, github_page=1, github_attempt=1))
        self.assertEqual(transport.call_count, 1)
        self.assertNotIn('fixture-token', str(transport.call_args.args))
        self.assertNotIn('fixture-token', str(transport.call_args.kwargs['env']))
        self.assertEqual(f.scheduled_refusal(ValueError('private text')), {'gate_site':'admit-term'})

    def test_github_reads_retry_only_bounded_transient_failures(self):
        def final(args, **kwargs):
            Path(args[args.index('--output')+1]).write_bytes(b'{"state":"active"}')
            self.assertNotIn('--location',args)
            return subprocess.CompletedProcess(args, 0, b'200\n')
        path = f'actions/workflows/{f.OPERATING_WORKFLOW_ID}'
        for code, meta, reason, retries in ((56,b'000\n','transport',2), (28,b'000\n','timeout',2),
                    (0,b'503\n','http',2), (0,b'429\n30','retry_after',1),
                    (0,b'503\n60','retry_after',1), (63,b'200\n','oversized',1),
                    (0,b'401\n','http',1), (0,b'403\n','http',1), (0,b'404\n','http',1)):
            with self.subTest(code=code,meta=meta), patch.object(f.time,'sleep'), patch.object(
                    f.subprocess,'run',return_value=subprocess.CompletedProcess([],code,meta)) as transport:
                with self.assertRaises(f.GitHubReadError) as caught:
                    f.get_github(path,'test')
                self.assertEqual((caught.exception.detail['github_read'],transport.call_count),(reason,retries))
        seen = []
        def transient(args, **kw):
            seen.append(args[-1])
            if len(seen)==1:
                return subprocess.CompletedProcess(args,56,b'000\n')
            return final(args,**kw)
        with patch.object(f.time,'sleep'),patch.object(f.subprocess,'run',side_effect=transient):
            self.assertEqual(f.get_github(path,'test'), {'state':'active'})
        self.assertEqual(len(seen),2)
        self.assertEqual(seen[0],seen[1])

    def test_github_pagination_requires_complete_consistent_authenticated_pages(self):
        path = 'actions/runs/123/jobs?filter=all&per_page=100'
        first = dict(total_count=51, jobs=[dict(id=i+1) for i in range(50)])
        last = dict(total_count=51, jobs=[dict(id=51)])
        def fetch(pages):
            calls=[]
            def read(operation,query,token,page,limit):
                self.assertEqual((operation,token),('actions/runs/123/jobs','test'))
                self.assertIn('per_page=50',query)
                self.assertIn('page='+str(page),query)
                calls.append(page)
                return json.dumps(pages.pop(0)).encode()
            with patch.object(f,'github_page',side_effect=read):
                result=f.get_github(path,'test')
            self.assertEqual(calls,[1,2,1])
            return result
        self.assertEqual([r['id'] for r in fetch([first,last,first])['jobs']],list(range(1,52)))
        for pages in ([first,dict(last,jobs=[])],[first,dict(last,total_count=52)],
                      [first,dict(last,jobs=[dict(id=1)])],[dict(first,total_count=101)],
                      [first,last,dict(first,jobs=first['jobs'][::-1])]):
            with self.subTest(pages=len(pages)), self.assertRaises(f.GitHubReadError):
                fetch(pages)
        with patch.object(f,'github_page',return_value=b'{'):
            with self.assertRaises(f.GitHubReadError) as caught:f.get_github(path,'test')
            self.assertEqual(caught.exception.detail['github_read'],'malformed_json')

    def test_only_the_job_log_may_follow_a_signed_redirect(self):
        raw=b'2026-12-01T00:00:00Z fixture\n'
        def read(args,**kwargs):
            self.assertIn('--location',args)
            self.assertNotIn('--location-trusted',args)
            self.assertEqual(args[args.index('--proto-redir')+1],'=https')
            self.assertEqual(args[args.index('--header')+1],'@-')
            Path(args[args.index('--output')+1]).write_bytes(raw)
            return subprocess.CompletedProcess(args,0,b'200\n')
        with patch.object(f.subprocess,'run',side_effect=read):
            self.assertEqual(f.get_github('actions/jobs/123/logs','test'),raw)



    def test_standing_checkpoint_duplicate_and_next_day(self):
        import copy
        import os
        self.standing_fixture()
        grant=self.admit()
        groups,caps=fixture(end=grant['cutoff'])
        child=build(groups,caps,end=grant['cutoff'],prior=self.files)
        charged=self.runs[-1]
        charged.update(status='completed',conclusion='success')
        with patch.dict(os.environ,GIT_COMMITTER_DATE='2026-10-06T01:55:00Z'):
            self.commit_product(child)
            self.git('commit','--amend','-qm',
                     w.snotel_commit_subject(dict(GITHUB_RUN_ID=str(charged['id']),SNOTEL_DELIVERY_POLICY=self.digest)))
        self.source=self.git('rev-parse','HEAD')
        proof=copy.deepcopy(self.proofs[self.anchor['id']])
        for j in proof['jobs']:
            j.update(run_id=charged['id'],head_sha=charged['head_sha'])
            for step in j['steps']:
                step.update(conclusion='success',started_at='2026-10-06T01:54:59Z',completed_at='2026-10-06T01:55:01Z')
        self.proofs[charged['id']]=proof
        cur=self.run_row(900006,6,'schedule','2026-10-06T02:15:00Z','in_progress',None)
        self.clock=f.utc(cur['created_at'])
        self.env.update(GITHUB_SHA=self.source,GITHUB_WORKFLOW_SHA=self.source,GITHUB_RUN_NUMBER='6',
                        GITHUB_RUN_ID='900006',SNOTEL_JOB_STARTED=str(int(self.clock.timestamp())-3))
        # Return a full first page. Ancient run numbers and their artifacts are outside this query.
        charged['run_number'],cur['run_number'] = 1505,1506
        self.env['GITHUB_RUN_NUMBER']='1506'
        self.runs=[charged,cur]
        earlier=[dict(charged,id=800000+i,run_number=1504-i) for i in range(98)]
        get=self.get
        def recent(path):
            if path==f"actions/workflows/{f.OPERATING_WORKFLOW_ID}/runs?per_page=100":
                return dict(total_count=1506,workflow_runs=[cur,charged,*earlier])
            if path==f"actions/runs/{charged['id']}":return charged
            if path==f"actions/runs/{self.anchor['id']}":self.fail('Original anchor requested after rollover')
            return get(path)
        self.get=recent
        for prior_kind, current_kind in (('workflow_dispatch','schedule'),('schedule','workflow_dispatch')):
            with (patch.dict(charged,event=prior_kind),patch.dict(cur,event=current_kind),
                  patch.dict(self.env,GITHUB_EVENT_NAME=current_kind,WINDOW_END='',
                             SCHEDULE=f.DAILY_CRON if current_kind == 'schedule' else '')):
                self.assertEqual(self.admit(),dict(already_delivered=True))
        self.clock=f.utc('2026-10-07T02:15:00Z')
        cur['created_at']=self.clock.strftime('%Y-%m-%dT%H:%M:%SZ')
        self.env['SNOTEL_JOB_STARTED']=str(int(self.clock.timestamp())-2)
        self.assertEqual(self.admit()['cutoff'],'2026-10-05')
        with patch.dict(proof['jobs'][1]['steps'][6],conclusion='skipped'),self.assertRaisesRegex(ValueError,'acknowledged'):
            self.admit()
        with patch.dict(charged,run_attempt=2),self.assertRaises(ValueError):self.admit()
        with patch.dict(cur,run_number=1507),self.assertRaises(ValueError):self.admit()

        # The next actual delivery must also accept the completed duplicate's
        # original step graph. Its provider and publisher never ran.
        cur.update(status='completed',conclusion='success',created_at='2026-10-06T02:15:00Z')
        result = copy.deepcopy(proof)
        for job in result['jobs']:
            job.update(run_id=cur['id'],head_sha=cur['head_sha'])
        for step in result['jobs'][0]['steps'][5:7]:
            step['conclusion']='skipped'
        result['jobs'][1].update(conclusion='skipped',steps=[])
        self.proofs[cur['id']]=result
        following=self.run_row(900007,1507,'schedule','2026-10-07T02:15:00Z','in_progress',None)
        self.env.update(GITHUB_RUN_NUMBER='1507',GITHUB_RUN_ID='900007')
        def with_duplicate(path):
            if path==f"actions/workflows/{f.OPERATING_WORKFLOW_ID}/runs?per_page=100":
                return dict(total_count=1507,workflow_runs=[following,cur,charged,*earlier[:97]])
            return recent(path)
        self.get=with_duplicate
        self.assertEqual(self.admit()['cutoff'],'2026-10-05')
        with patch.dict(result['jobs'][0]['steps'][5],conclusion='cancelled'),self.assertRaises(ValueError):
            self.admit()

    def test_enrolled_queue_requires_exact_peer_workflow(self):
        self.term_fixture()
        wf = 288862661
        path = f.QUEUED_WORKFLOWS[wf]
        oid = 'd'*40
        reviewed = 'e'*40
        self.active = [dict(id=88,workflow_id=wf,head_sha=self.source,status='queued',
                            run_attempt=1,head_branch='main',path=path,event='schedule',
                            repository=dict(id=1247282299),head_repository=dict(id=1247282299))]
        from unittest.mock import Mock
        reader = Mock()
        reader.git.return_value = oid.encode()
        f.term_nonconflict(reader,900005,self.get,reviewed)
        self.assertEqual(reader.git.call_count, 2)
        reader.git.assert_called_with(['show',reviewed+':'+path])
        original=(b'jobs:\n  prepare-candidate:\n    concurrency:\n'
                  b'      group: nrcs-provider-preparation\n    steps:\n'
                  b'      - name: Retain the verified generation\n        run: echo ok\n')
        changed=original.replace(b'      - name: Retain the verified generation\n',
            b"      - name: ${{ steps.readback.outputs.receipt_step || 'Retain the verified generation' }}\n")
        reader.git.side_effect=lambda args: original if args[-1].startswith(reviewed) else changed
        f.term_nonconflict(reader,900005,self.get,reviewed)
        self.proofs[88] = dict(total_count=0,jobs=[])
        reader.git.side_effect = lambda args: oid.encode() if args[-1].startswith(reviewed) else b'0'*40
        with self.assertRaisesRegex(ValueError,'Unknown peer jobs'):
            f.term_nonconflict(reader,900005,self.get,reviewed)
        peer = self.active[0]
        peer['status'] = 'in_progress'
        job = dict(id=33,run_id=88,head_sha=self.source,run_attempt=1,
                   name='prepare-candidate',status='in_progress',conclusion=None)
        self.proofs[88] = dict(total_count=1,jobs=[job])
        with self.assertRaisesRegex(ValueError,'active or unresolved'):
            f.term_nonconflict(reader,900005,self.get,reviewed)
        job.update(status='completed',conclusion='success')
        f.term_nonconflict(reader,900005,self.get,reviewed)

    def test_operating_imports_are_independent(self):
        # Use the same two entry modules as the hosted job in a fresh interpreter.
        code = ("import sys; import snotel_first_run, soil_network_workflow; "
                "snotel_first_run.operating_paths(); "
                "assert not {'dendra_candidate', 'scan_soil_moisture_publisher'}.intersection(sys.modules)")
        subprocess.run([sys.executable, '-B', '-c', code], cwd=Path(f.__file__).parent, check=True)

    def test_dependency_changes_across_reviewed_event_and_fresh_main(self):
        unrelated = ('scripts/scan_soil_moisture_publisher.py', 'scripts/build_snow_pillow_latest.R',
                     'tests/soil_moisture/test_scan_failure_recording.py', 'scripts/dendra_candidate.py',
                     'tests/soil_moisture/test_snotel_origin.py', 'tests/soil_moisture/test_snotel_snapshot.py')
        relevant = (f.WORKFLOW, w.SNOTEL_CATALOG, 'scripts/soil_moisture/snotel_transport.py',
                    'scripts/main_publisher.py', 'scripts/soil_moisture/__init__.py')
        reader = w.SnotelGitReader(self.repo)
        original_get = self.get
        cases = [unrelated] + [(path,) for path in relevant] + [('docs/data/snotel-sms/extra.json',)]
        for paths in cases:
            with self.subTest(paths=paths):
                for name in paths:
                    path = self.repo/name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text('fixture change')
                self.git('add', '--', *paths)
                self.git('commit', '-qm', 'Fixture change')
                child = self.git('rev-parse', 'HEAD')
                self.git('checkout', '-q', '--detach', self.parent)
                def get(path):
                    return {'object': {'sha': child}} if path == 'git/ref/heads/main' else original_get(path)
                with patch.object(self, 'get', get):
                    if paths == unrelated:
                        self.assertEqual(self.admit()['prior']['generation'], self.gen)
                        prior = f.check_product_lineage(reader, self.policy, child, 0, '2026-10-02')
                        self.assertEqual(prior['generation'], self.gen)
                    else:
                        with self.assertRaisesRegex(ValueError, 'Read-only Git object lookup failed'):
                            self.admit()
                        if paths[0] in relevant:
                            with self.assertRaisesRegex(ValueError, 'Read-only Git object lookup failed'):
                                f.check_product_lineage(reader, self.policy, child, 0, '2026-10-02')

    def test_manual_two_phase_and_refusals(self):
        grant=self.admit()
        self.assertEqual(grant,self.admit('publish'))
        self.assertEqual((grant['prior']['generation'],grant['source_sha'],grant['cutoff']),(self.gen,self.source,'2026-10-02'))
        for name,bad in [('GITHUB_SHA','f'*40),('ROSTER_PIN','0'*64),('GITHUB_RUN_NUMBER','4'),
                         ('GITHUB_RUN_ATTEMPT','2'),('NRCS_CLEARANCE',''),('PROVIDER_HOLD','true'),
                         ('RELEASE_APPROVED','false'),('BOOTSTRAP','true'),('WINDOW_END',''),
                         ('GITHUB_REF','refs/heads/test'),('SNOTEL_JOB_STARTED','1')]:
            with self.subTest(name=name),patch.dict(self.env,{name:bad}),self.assertRaises(ValueError):self.admit()
        for raw in ('','{}','{"x":1,"x":2}'):
            with self.assertRaises(ValueError):self.admit(raw=raw)
        for key,val in [('first_cutoff','2026-10-01'),('reviewed_head','0'*40),('predecessor_generation','0'*64),
                        ('slots',2),('limits',dict(f.LIMITS,attempts=33))]:
            with self.subTest(key=key),patch.dict(self.policy,{key:val}),self.assertRaises(ValueError):self.admit()
        with patch.object(self,'clock',f.utc('2026-10-03T21:12:00Z')),self.assertRaises(ValueError):self.admit()
        self.active=[dict(id=123,workflow_id=287560809)]
        with self.assertRaisesRegex(ValueError,'Shared NRCS'):self.admit()
        self.active=[];self.missing=True
        with self.assertRaisesRegex(ValueError,'Incomplete'):self.admit()
        self.missing=False;self.runs.append(dict(self.runs[-1],id=900099))
        with self.assertRaises(ValueError):self.admit()

    def test_prior_proof_cannot_be_replaced_by_absence(self):
        grant=self.admit()
        self.env['RUNNER_TEMP']=str(self.repo)
        proof=dict(source_sha=self.source,run_id=self.env['GITHUB_RUN_ID'],attempt='1',test_stub=False,
                   catalog_sha256=self.policy['catalog_sha256'],roster_sha256=self.policy['roster_sha256'],
                   stations=32,sensors=98,checked_at_utc=self.clock.strftime('%Y-%m-%dT%H:%M:%SZ'),
                   product_absent=False,prior=grant['prior'])
        path=self.repo/'snotel-real-reader-check.json'
        path.write_text(json.dumps(proof))
        self.assertEqual(f.require_source_proof(self.env,grant,self.clock),proof)
        for changes in ({'product_absent':True},{'prior':None},{'prior':dict(grant['prior'],commit='a'*40)}):
            path.write_text(json.dumps(dict(proof,**changes)))
            with self.assertRaises(ValueError):f.require_source_proof(self.env,grant,self.clock)

    def test_two_consecutive_daily_slots_require_verified_prior(self):
        self.policy.update(event='schedule',slots=2,python_version='3.12.3',predecessor_run_id=900002)
        self.anchor.update(id=900002,conclusion='success')
        self.runs[-1]['event']='schedule';self.env['GITHUB_EVENT_NAME']='schedule'
        self.bind(self.gen,'2026-10-02');self.admit()
        groups,caps=fixture(end='2026-10-02',mode='mixed')
        child=build(groups,caps,end='2026-10-02',prior=self.files)
        self.source=self.commit_product(child)
        self.env.update(GITHUB_SHA=self.source,GITHUB_WORKFLOW_SHA=self.source,GITHUB_RUN_NUMBER='4',GITHUB_RUN_ID='900004')
        self.clock=f.utc('2026-10-04T18:12:00Z')
        self.runs[-1].update(status='completed',conclusion='success')
        self.runs.append(self.run_row(900004,4,'schedule','2026-10-04T18:11:30Z','in_progress',None))
        with self.assertRaisesRegex(ValueError,'clearance'):self.admit()
        self.bind(json.loads(child[w.ss.PATHS[1]])['generation'],'2026-10-03')
        self.assertEqual(self.admit()['cutoff'],'2026-10-03')
        self.ack=False
        with self.assertRaisesRegex(ValueError,'acknowledgment'):self.admit()
        self.ack=True;self.runs[1]['conclusion']='failure'
        with self.assertRaisesRegex(ValueError,'Ambiguous'):self.admit()
        self.runs.pop(1)
        with self.assertRaisesRegex(ValueError,'history'):self.admit()

    def test_manual_restore_after_proved_unspent_scheduled_slot(self):
        skipped=self.run_row(800003,3,'schedule','2026-10-02T18:15:00Z','completed','skipped')
        self.runs.insert(1,skipped)
        self.runs[-1].update(id=900004,run_number=4)
        self.env.update(GITHUB_RUN_NUMBER='4',GITHUB_RUN_ID='900004')
        self.policy['first_run']=4;self.bind(self.gen,'2026-10-02')
        with self.assertRaisesRegex(ValueError,'No-spend'):self.admit()
        original=self.get
        def with_jobs(path):
            if path.startswith('actions/runs/800003/jobs?'):
                jobs=[dict(id=i,name=name,run_attempt=1,conclusion='skipped',steps=[])
                      for i,name in enumerate(('prepare-candidate','publish-to-main'))]
                return dict(total_count=2,jobs=jobs)
            return original(path)
        with patch.object(self,'get',with_jobs):
            self.assertEqual(self.admit()['cutoff'],'2026-10-02')
            skipped['conclusion']='failure'
            with self.assertRaisesRegex(ValueError,'Intervening'):self.admit()

    def test_stale_or_short_external_clearance(self):
        original=self.env['NRCS_CLEARANCE']
        for change in (original.replace('18:12:00Z','17:31:00Z'),original.replace('21:11:00Z','20:11:00Z')):
            with patch.dict(self.env,NRCS_CLEARANCE=change),self.assertRaisesRegex(ValueError,'Clearance validity'):
                self.admit()

    def test_existing_cutoff_and_ambiguous_predecessor_refuse(self):
        with self.assertRaisesRegex(ValueError,'already queried'):
            f.check_product_lineage(w.SnotelGitReader(self.repo),self.policy,self.source,0,'2026-10-01')
        self.anchor.update(id=900002);self.policy['predecessor_run_id']=900002
        self.bind(self.gen,'2026-10-02')
        with self.assertRaisesRegex(ValueError,'Unresolved prior spend'):self.admit()


if __name__=='__main__':
    unittest.main(verbosity=2)
