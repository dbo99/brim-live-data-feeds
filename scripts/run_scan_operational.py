"""Bounded SCAN child output/footprint. Raw provider logs never enter Actions logs."""
import argparse, json, os, pathlib, resource, signal, stat, subprocess, time

PRODUCTS=("scan_soil_moisture_latest.geojson","scan_soil_moisture_latest_summary.json",
          "scan_soil_moisture_current_wy_trace.csv","scan_soil_moisture_current_wy_trace_summary.json","scan_depth_style.csv")

R_OUTCOMES={'BUILDER_EXCEPTION','ACCOUNT_REJECTED','RUNTIME_RECEIPT_FAILURE','BUILT_ACCOUNT_COMPLETE'}
PHASES={'RUNTIME_ADMISSION','BUILDER','ACCOUNT_SNAPSHOT','ACCOUNT_PREDICATE','RECEIPT_WRITE','COMPLETE'}
ERRORS={'NONE','SCAN_FATAL','SIMPLE_ERROR','OTHER_ERROR'}
ACCOUNT_REFUSALS={'NONE','NOT_EVALUATED','ACCOUNT_SHAPE','FATAL_PRESENT','REQUEST_COUNT_TYPE',
                 'RECEIPT_COUNT_TYPE','RECEIPT_SHAPE','RECEIPT_STATE','RECEIPT_STATUS',
                 'RECEIPT_ATTEMPT','RECEIPT_METHOD','RECEIPT_IDENTITY','RECEIPT_BYTES','TIMEOUT_NONFINITE_TYPE',
                 'TIMEOUT_LIMIT','TOTAL_BYTES','BYTE_SUM','SNAPSHOT_EXCEPTION',
                 'PREDICATE_EXCEPTION','RECEIPT_EXCEPTION'}

def diagnostic_json(path):
    # Never return arbitrary file content in an exception or public diagnostic.
    if path.is_symlink() or not path.is_file() or path.stat().st_size>65536:
        return None
    try:
        from scan_operational_guard import unique_fields
        value=json.loads(path.read_text(), object_pairs_hook=unique_fields)
        return value if isinstance(value,dict) else None
    except (OSError,ValueError):
        return None

def bounded_state(root,name):
    value=diagnostic_json(root/name/'bounded.json')
    if value is None:return 'MISSING'
    if 'reason' not in value or value['reason'] is not None or value.get('remaining_owned_processes')!=[]:
        return 'SUPERVISOR_FAILURE'
    code=value.get('returncode')
    if type(code) is not int:return 'MISSING'
    if name=='scan-acquisition-bounded' and code not in (0,1):return 'SUPERVISOR_FAILURE'
    return 'SUCCESS' if code==0 else 'CHILD_FAILURE'

def accounted_failure(root, runtime):
    """Account a failed child only after positive supervision and admission evidence."""
    import hashlib
    from scan_operational_guard import DAY, FAILURE_INPUTS, Refused, date_value, failed_capture, station_repeat, unique_fields

    control = root / 'scan-control'
    supervised = diagnostic_json(root / 'scan-acquisition-bounded/bounded.json') or {}
    if ('reason' not in supervised or supervised['reason'] is not None
            or supervised.get('remaining_owned_processes') != [] or type(supervised.get('returncode')) is not int
            or supervised['returncode'] != 1):
        return None
    env = os.environ
    try:
        records = {k: diagnostic_json(control / (k + '.json')) for k in FAILURE_INPUTS if k != 'runtime-account'}
        records['runtime-account'] = runtime
        policy = env['SCAN_DAILY_PILOT_JSON']
        standing = json.loads(policy, object_pairs_hook=unique_fields)
        if standing['kind'] != 'standing':
            return None
        pin = standing.get('runtime_signature')
        if (env['GITHUB_EVENT_NAME'] not in ('schedule', 'workflow_dispatch') or env['GITHUB_RUN_ATTEMPT'] != '1'
                or (pin is not None and pin != records['approval-pre-acquisition']['runtime_signature'])):
            return None
        return failed_capture(records, int(env['GITHUB_RUN_ID']), env['GITHUB_SHA'],
                              date_value(env['SCAN_SOURCE_CUTOFF_DATE']) + DAY, hashlib.sha256(policy.encode()).hexdigest(),
                              records['approval-initial']['predecessor_commit'], repeat=station_repeat(standing))
    except (KeyError, ValueError, TypeError, AttributeError, Refused):
        return None


def finalize(root,build,validation,metadata):
    """Independent always-step. Raw child logs are never opened or uploaded."""
    states={'success','failure','cancelled','skipped'}
    build=build if build in states else 'unverified'
    validation=validation if validation in states else 'unverified'
    metadata=metadata if metadata in states else 'unverified'
    runtime=diagnostic_json(root/'scan-control/runtime-account.json') or {}
    status=runtime.get('status')
    status=status if isinstance(status,str) and status in R_OUTCOMES else 'UNVERIFIED'
    phase=runtime.get('phase');phase=phase if isinstance(phase,str) and phase in PHASES else 'UNVERIFIED'
    error=runtime.get('exception_class');error=error if isinstance(error,str) and error in ERRORS else 'UNVERIFIED'
    refusal=runtime.get('account_refusal')
    refusal=refusal if isinstance(refusal,str) and refusal in ACCOUNT_REFUSALS else 'UNVERIFIED'
    supervised=bounded_state(root,'scan-acquisition-bounded')
    if build=='skipped':outcome='NOT_RUN'
    elif supervised in {'MISSING','SUPERVISOR_FAILURE'} or build=='cancelled':outcome='SUPERVISOR_FAILURE'
    elif build=='failure' and status in R_OUTCOMES-{'BUILT_ACCOUNT_COMPLETE'} and supervised=='CHILD_FAILURE':outcome=status
    elif build=='failure' and status=='UNVERIFIED' and supervised=='CHILD_FAILURE':outcome='RUNTIME_RECEIPT_FAILURE'
    elif build!='success' or supervised!='SUCCESS':outcome='SUPERVISOR_FAILURE'
    elif status!='BUILT_ACCOUNT_COMPLETE' or refusal!='NONE' or runtime.get('account_predicate') is not True:outcome='RUNTIME_RECEIPT_FAILURE'
    elif validation!='success' or bounded_state(root,'scan-validation-bounded')!='SUCCESS':
        outcome='VALIDATION_FAILURE' if validation=='failure' and bounded_state(root,'scan-validation-bounded')=='CHILD_FAILURE' else 'SUPERVISOR_FAILURE'
    elif bounded_state(root,'scan-metadata-bounded') in {'MISSING','SUPERVISOR_FAILURE'}:outcome='SUPERVISOR_FAILURE'
    elif metadata!='success' or bounded_state(root,'scan-metadata-bounded')!='SUCCESS':outcome='RUNTIME_RECEIPT_FAILURE'
    else:outcome='VALIDATED_CANDIDATE'
    if outcome in {'BUILDER_EXCEPTION', 'ACCOUNT_REJECTED'} and validation == metadata == 'skipped':
        # Only the accounting step can succeed. The failed build still blocks all product steps.
        outcome = accounted_failure(root, runtime) or outcome
    record=dict(schema='scan-safe-failure-1',outcome=outcome,runtime_status=status,
                phase=phase,exception_class=error,account_refusal=refusal,build_step=build,
                validation_step=validation,metadata_step=metadata,
                acquisition_supervision=supervised,raw_logs_public=False)
    control=root/'scan-control';control.mkdir(exist_ok=True)
    with (control/'failure-summary.json').open('x') as f:
        json.dump(record,f,sort_keys=True);f.write('\n');f.flush();os.fsync(f.fileno())
    print('SCAN diagnostic '+outcome)
    return 0 if outcome in {'VALIDATED_CANDIDATE', 'ACCOUNTED_ENDPOINT_504', 'ACCOUNTED_STATION_HTTP_FAILURE'} else 1

def audit_candidate(root,account):
    import hashlib
    from scan_operational_guard import (request_plan, campaign_reservation, station_repeat,
                                         measured_failure, repeated_station, unique_fields)
    expected={'candidate/docs/data/'+p for p in PRODUCTS}|{'candidate-metadata.json'}
    entries=list(root.rglob('*'))
    assert not any(p.is_symlink() for p in entries), 'Linked artifact'
    assert {str(p.relative_to(root)) for p in entries if p.is_file()}==expected,'Artifact disclosure boundary'
    assert sum(p.stat().st_size for p in entries if p.is_file())<=64*1024**2,'Artifact byte limit'
    value = diagnostic_json(account)
    reservation = diagnostic_json(account.with_name('campaign-reservation.json'))
    plan = reservation['request_plan']
    actual = value['account']
    assert reservation['state'] == 'UNKNOWN_RESERVED_BEFORE_LAUNCH'
    cutoff = os.environ['SCAN_SOURCE_CUTOFF_DATE']
    assert reservation['source_cutoff_date'] == cutoff
    assert plan == request_plan(pathlib.Path(__file__).resolve().parents[1], cutoff)
    assert value['status'] == 'BUILT_ACCOUNT_COMPLETE' and actual['fatal'] is None
    raw = os.environ.get('SCAN_DAILY_PILOT_JSON') or '{}'
    repeat = station_repeat(json.loads(raw, object_pairs_hook=unique_fields))
    assert repeat == ('station_503_retry' in reservation)
    rows = actual['receipts']
    failed = None
    if repeat:
        digest = hashlib.sha256(raw.encode()).hexdigest()
        approval = diagnostic_json(account.with_name('approval-pre-acquisition.json'))
        assert approval['status'] == 'ADMITTED' and approval['policy_sha256'] == digest
        assert os.environ['SCAN_NRCS_CLEARANCE'] == 'schedule/standing/' + digest
        assert os.environ['SCAN_PROVIDER_HOLD'] == 'false'
        assert reservation == campaign_reservation(int(os.environ['GITHUB_RUN_ID']), cutoff, plan, True)
        for field, expected in (('source_sha', os.environ['GITHUB_SHA']), ('run_id', os.environ['GITHUB_RUN_ID']),
                                ('run_attempt', '1')):
            assert approval[field] == value[field] == expected
        assert approval['source_cutoff_date'] == cutoff
        measured_failure(actual, plan, repeat=True)
        if len(rows) == len(plan)+1:
            failed = repeated_station(rows, plan)
            plan = plan + [plan[failed]]
    assert type(actual['requests']) is int and actual['requests'] == len(rows) == len(plan)
    for attempt, (key, receipt) in enumerate(zip(plan, rows), start=1):
        assert type(receipt['attempt']) is int and receipt['attempt'] == attempt
        assert receipt['request_key'] == key
        assert receipt['method'] == ('GET' if attempt == 1 else 'POST')
        assert receipt['state'] == 'COMPLETE' and receipt['status'] == (503 if attempt-1 == failed else 200)
        assert type(receipt['body_bytes']) is int and 0 <= receipt['body_bytes'] <= 2097152
        assert type(receipt['timeout_seconds']) in (float, int) and 0 < receipt['timeout_seconds'] <= 20
    assert type(actual['body_bytes']) is int
    assert sum(r['body_bytes'] for r in actual['receipts']) == actual['body_bytes'] <= 182452224
    assert value['account_refusal']=='NONE' and value['account_predicate'] is True
    assert value['raw_provider_errors_disclosed'] is False


def bounded(argv,out,roots,seconds,file_limit=256*1024**2,trigger=8*1024**3):
    out.mkdir(parents=True,exist_ok=False)
    start=time.monotonic();p=None;reason=None;peak=0
    def interrupted(signum, frame):raise InterruptedError('supervisor termination')
    old_handler=signal.signal(signal.SIGTERM,interrupted)
    def limits():resource.setrlimit(resource.RLIMIT_FSIZE,(file_limit,file_limit));os.umask(0o077)
    try:
        with (out/'child.stdout').open('xb') as stdout,(out/'child.stderr').open('xb') as stderr:
            env = None
            if out.name == 'scan-acquisition-bounded':
                # The outer watchdog starts before R constructs its meter.
                # Pass its earlier deadline solely to constrain the extra POST.
                end = int(time.time() + seconds - (time.monotonic() - start))
                env = dict(os.environ, SCAN_CHILD_DEADLINE_EPOCH=str(end))
            p=subprocess.Popen(argv,stdout=stdout,stderr=stderr,start_new_session=True,preexec_fn=limits,env=env)
            while True:
                # These are mutable child scratch trees, not strict source pins.
                # Files removed by the child between enumeration and lstat add
                # no currently retained blocks; other errors still refuse.
                size=0
                for base in roots:
                    for q in base.rglob('*'):
                        try:s=q.lstat()
                        except FileNotFoundError:continue
                        if stat.S_ISREG(s.st_mode):size+=s.st_blocks*512
                peak=max(peak,size)
                if size>=trigger:reason='FOOTPRINT_TRIGGER'
                if os.fstat(stdout.fileno()).st_size+os.fstat(stderr.fileno()).st_size>16*1024**2:reason='LOG_TRIGGER'
                if time.monotonic()-start>seconds:reason='TIME_LIMIT'
                if reason or p.poll() is not None:break
                time.sleep(.2)
            if reason and p.poll() is None:os.killpg(p.pid,signal.SIGTERM)
            try:p.wait(timeout=5)
            except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=5)
    finally:
        if p and p.poll() is None:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=5)
        if p:
            rows=subprocess.check_output(['ps','-axo','pid=,pgid=,stat='],text=True,timeout=2).splitlines()
            alive=[r for r in rows if len(r.split())==3 and int(r.split()[1])==p.pid and not r.split()[2].startswith('Z')]
            if alive:
                reason='OWNED_DESCENDANT_REMAINED';os.killpg(p.pid,signal.SIGKILL)
                time.sleep(.2)
                rows=subprocess.check_output(['ps','-axo','pid=,pgid=,stat='],text=True,timeout=2).splitlines()
                alive=[r for r in rows if len(r.split())==3 and int(r.split()[1])==p.pid and not r.split()[2].startswith('Z')]
        else:alive=[]
        result={'returncode':p.returncode if p else None,'reason':reason,'elapsed_seconds':time.monotonic()-start,'peak_sampled_allocated_bytes':peak,'footprint_trigger_bytes':trigger,'per_file_limit_bytes':file_limit,'instantaneous_aggregate_cap_proven':False,'remaining_owned_processes':alive,'raw_logs_public':False}
        (out/'bounded.json').write_text(json.dumps(result,sort_keys=True)+'\n')
        signal.signal(signal.SIGTERM,old_handler)
    print('SCAN bounded child '+('PASS' if p.returncode==0 and reason is None and not alive else 'FAILED'))
    return p.returncode if reason is None and not alive else 125

def main():
    import sys
    if len(sys.argv)==6 and sys.argv[1]=='finalize':
        try:code=finalize(pathlib.Path(sys.argv[2]),*sys.argv[3:])
        except Exception:
            print('SCAN diagnostic RUNTIME_RECEIPT_FAILURE');code=1
        raise SystemExit(code)
    if len(sys.argv)==4 and sys.argv[1]=='audit-candidate':
        audit_candidate(pathlib.Path(sys.argv[2]),pathlib.Path(sys.argv[3]));raise SystemExit(0)
    p=argparse.ArgumentParser();p.add_argument('--output',type=pathlib.Path,required=True);p.add_argument('--root',type=pathlib.Path,action='append',required=True);p.add_argument('--seconds',type=int,required=True);p.add_argument('command',nargs=argparse.REMAINDER);a=p.parse_args();assert 0<a.seconds<=3300
    assert a.command[0]=='--';raise SystemExit(bounded(a.command[1:],a.output,a.root,a.seconds))

if __name__=='__main__':
    try:main()
    except Exception:
        # Launch, audit, filesystem and supervisor exception text can contain
        # private paths or provider content. Detailed child logs stay local.
        print('SCAN wrapper RUNTIME_RECEIPT_FAILURE')
        raise SystemExit(1)
