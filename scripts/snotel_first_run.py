"""Standing and finite successor admission and private preparation supervision.

Manual grants bind an exact run. A scheduled term binds reviewed source, an
acknowledged predecessor, finite source days and the daily release time.
Only positive, explicitly selected accounting is printed; raw source and failures
remain in the private runner directory, never an Actions artifact.
"""
import argparse
import hashlib
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import platform
import re
import signal
import subprocess
import sys
import time

REPO = 'dbo99/brim-live-data-feeds'
WORKFLOW = '.github/workflows/build-snotel-sms-current-wy.yml'
LIMITS = dict(attempts=32, station_bytes=1048576, station_seconds=60,
              total_bytes=33554432, total_seconds=1920, finalization_seconds=120)
def require(value, label):
    if not value:
        raise ValueError(label)


def utc(value):
    require(isinstance(value, str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value), 'UTC format')
    return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)


# The first two hosted grants are permanently spent. The second campaign was
# positively accounted before the separately authenticated retained publication.
ACCOUNTED_R9 = 43298591880
OPERATING_WORKFLOW_ID = 398301342
SHARED_WORKFLOWS = {OPERATING_WORKFLOW_ID, 287560809, 288862661}
SLOT_LENGTH = timedelta(hours=3)
DAILY_CRON = '11 18 * * *'
TERM_VERSION = 'snotel-successor-2'
STANDING = 'snotel-standing-1'
BACKUP_CRON = '37 13 * * *'
# The acknowledged manual predecessor and the closed commissioning slots.
COMMISSIONING_WORKFLOW = 'f15565d1c62dcc576e82c2d0c06182f9850c8683'
# Reviewed source for the old scheduled workflow during a successor cutover.
PRE_QUEUE_SOURCE = '8444683c60cf1567f6fc1ee652ed3c97267cf57a'
PRE_QUEUE_WORKFLOW = '2cf75b71f5d339226a1fed7a76029c1cb184e37f'
TERM_STEP = 'Check scheduled term before acquisition'
BUILD_STEP = 'Prepare complete bounded current-WY candidate'
UPLOAD_STEP = 'Upload only the validated public candidate'


# Enrollment is checked at source release. Compare the peer's immutable
# workflow to that release, so unrelated main commits do not change membership.
QUEUED_WORKFLOWS = {
    OPERATING_WORKFLOW_ID: WORKFLOW,
    287560809: ".github/workflows/build-scan-soil-moisture-latest.yml",
    288862661: ".github/workflows/build-snow-pillow-latest.yml",
}


def peer_queue_source(text):
    # A step's display name cannot change the job that owns its provider lock.
    # Keep every executable line, job, permission and concurrency setting in the comparison.
    label = r"(?m)^      - name: (?:[A-Za-z][^\r\n]*|\$\{\{ [^\r\n]+ \}\})$"
    return re.sub(label, "      - name:", text)


def queued_under_lock(run, workflow_source, reviewed):
    path = QUEUED_WORKFLOWS.get(run["workflow_id"])
    if (path is None or run["event"] not in ("schedule", "workflow_dispatch")
            or run["head_branch"] != "main" or run["run_attempt"] != 1
            or (run.get("repository") or {}).get("id") != 1247282299
            or (run.get("head_repository") or {}).get("id") != 1247282299
            or run["path"] != path or not re.fullmatch("[0-9a-f]{40}", run["head_sha"])):
        return False
    return peer_queue_source(workflow_source(run["head_sha"] + ":" + path)) == peer_queue_source(workflow_source(reviewed + ":" + path))


def strict_object(raw, cap):
    require(isinstance(raw, str) and 0 < len(raw.encode()) <= cap, 'Missing or oversized policy')
    def unique(items):
        obj = dict(items)
        require(len(obj) == len(items), 'Duplicate policy key')
        return obj
    return json.loads(raw, object_pairs_hook=unique)


def read_policy(raw):
    # The private witness bundle is bounded separately from ordinary policies.
    policy = strict_object(raw, 32768)
    if isinstance(policy, dict) and 'historical_disposition' in policy:
        ordinary = {k:v for k,v in policy.items() if k != 'historical_disposition'}
        require(policy.get('version') == STANDING and len(json.dumps(ordinary).encode()) <= 4096,
                'Historical disposition requires bounded standing authority')
    else:
        require(len(raw.encode()) <= 4096, 'Oversized ordinary policy')
    return policy


def slot(policy, env, clock):
    fields = {'version', 'event', 'reviewed_head', 'predecessor_commit', 'predecessor_generation',
              'predecessor_run_id', 'first_run', 'first_start_utc', 'first_cutoff', 'slots',
              'catalog_sha256', 'roster_sha256', 'limits', 'python_version'}
    require(isinstance(policy, dict), 'Successor policy')
    standing = policy.get('version') == STANDING
    term = standing or policy.get('version') == TERM_VERSION
    if term:
        fields = (fields - {'first_run'}) | {'daily_release_utc'}
    if standing:
        fields.remove('slots')
        for field in ('prior_gate_source', 'prior_qualification_source'):
            if field in policy:
                fields.add(field)
                pins = policy[field] if field == 'prior_gate_source' and isinstance(policy[field], list) else [policy[field]]
                require(pins and all(isinstance(pin, str) and re.fullmatch('[0-9a-f]{40}', pin) for pin in pins)
                        and len(set(pins)) == len(pins), 'Prior scheduled source')
        if 'historical_disposition' in policy:
            fields.add('historical_disposition')
            bundle = policy['historical_disposition']
            require(isinstance(bundle,dict) and set(bundle) == {'digest','record','witnesses'}
                    and isinstance(bundle['record'],str) and isinstance(bundle['digest'],str)
                    and hashlib.sha256(bundle['record'].encode()).hexdigest() == bundle['digest'],
                    'Unbound historical disposition')
        if 'reviewed_zero_spend' in policy:
            fields.add('reviewed_zero_spend')
            receipt = policy['reviewed_zero_spend']
            require(isinstance(receipt, dict) and set(receipt) == {'run_id', 'job_id', 'source_sha', 'log_sha256'}
                    and all(type(receipt[k]) is int and receipt[k] > 0 for k in ('run_id', 'job_id'))
                    and re.fullmatch('[0-9a-f]{40}', receipt['source_sha'])
                    and re.fullmatch('[0-9a-f]{64}', receipt['log_sha256']), 'Reviewed zero-spend receipt')
    require(set(policy) == fields and (term or policy['version'] == 'snotel-successor-1'), 'Successor policy')
    event = policy['event']
    require(env.get('GITHUB_ACTIONS') == 'true' and env.get('GITHUB_REPOSITORY') == REPO
            and env.get('GITHUB_REPOSITORY_ID') == '1247282299'
            and env.get('GITHUB_REF') == 'refs/heads/main' and env.get('GITHUB_REF_TYPE') == 'branch'
            and env.get('GITHUB_WORKFLOW_REF') == REPO+'/'+WORKFLOW+'@refs/heads/main'
            and env.get('GITHUB_WORKFLOW_SHA') == env['GITHUB_SHA']
            and (event == env.get('GITHUB_EVENT_NAME') or
                 (standing and event == 'schedule' and env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
                  and not env.get('WINDOW_END'))) and event in ('workflow_dispatch', 'schedule'),
            'Successor source event')
    for key in ('GITHUB_RUN_ID', 'GITHUB_RUN_NUMBER'):
        require(re.fullmatch(r'[1-9][0-9]*', env.get(key, '')), 'Run identity')
    require(env.get('GITHUB_RUN_ATTEMPT') == '1' and env.get('BOOTSTRAP') == 'false'
            and env.get('ACQUIRE') == env.get('PUBLISH') == env.get('RELEASE_APPROVED') == 'true',
            'Successor acquisition/publication modes')
    for key in ('reviewed_head', 'predecessor_commit'):
        require(re.fullmatch('[0-9a-f]{40}', policy[key]), 'Reviewed source/product commit')
    require(re.fullmatch('[0-9a-f]{40}', env['GITHUB_SHA']), 'Source commit')
    for key, var in [('catalog_sha256', 'CATALOG_PIN'), ('roster_sha256', 'ROSTER_PIN')]:
        require(re.fullmatch('[0-9a-f]{64}', policy[key]) and policy[key] == env.get(var), 'Catalog/roster')
    require(re.fullmatch('[0-9a-f]{64}', policy['predecessor_generation']), 'Prior generation')
    require(policy['limits'] == LIMITS and all(type(x) is int for x in policy['limits'].values()), 'Budgets')
    for key in (('predecessor_run_id',) if standing else ('predecessor_run_id','slots')):
        require(type(policy[key]) is int and policy[key] > 0, 'Finite run binding')
    max_slots = 28 if term else (7 if event == 'schedule' else 1)
    require((term or (type(policy['first_run']) is int and policy['first_run'] > 2))
            and (standing or 1 <= policy['slots'] <= max_slots),
            'Spent or unbounded run')
    start = utc(policy['first_start_utc'])
    if event == 'schedule':
        require(start.strftime('%H:%M:%S') == ('13:37:00' if standing else '18:11:00')
                and (env.get('SCHEDULE') in ((DAILY_CRON,BACKUP_CRON) if standing else (DAILY_CRON,))
                     if env.get('GITHUB_EVENT_NAME') == 'schedule' else not env.get('SCHEDULE')),
                'Scheduled slot')
    if term:
        require(event == 'schedule', 'Scheduled term only')
        require(re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', policy['daily_release_utc']), 'Daily release')
        first = (start - timedelta(hours=8, days=1)).date()
        year = first.year + (first.month >= 10)
        index = (clock - start).days
        require(index >= 0 and policy['first_cutoff'] == first.isoformat(), 'Before approved start')
        last_day = first + timedelta(days=index+1 if standing else policy['slots'])
        require(last_day.year + (last_day.month >= 10) == year, 'Annual preservation required')
        require(standing or index < policy['slots'], 'Outside authorized term')
        start += timedelta(days=index)
        hour, minute = map(int, policy['daily_release_utc'].split(':'))
        end = start.replace(hour=hour, minute=minute)
        if end <= start:
            end += timedelta(days=1)
        require(end <= (start + timedelta(days=1)).replace(hour=8, minute=0) and start <= clock < end,
                'Outside daily release window')
        return index, start, end, first + timedelta(days=index)
    index = int(env['GITHUB_RUN_NUMBER']) - policy['first_run']
    require(0 <= index < policy['slots'], 'Outside authorized run numbers')
    cutoff = (start - timedelta(hours=8, days=1)).date()
    require(policy['first_cutoff'] == cutoff.isoformat(), 'Source cutoff')
    start += timedelta(days=index)
    end = start + SLOT_LENGTH
    cutoff += timedelta(days=index)
    require(start <= clock < end and (end - timedelta(hours=8, days=1)).date() == cutoff, 'Slot window')
    if event == 'workflow_dispatch':
        require(env.get('WINDOW_END') == end.strftime('%Y-%m-%dT%H:%M:%SZ'), 'Manual deadline')
    return index, start, end, cutoff


# Metadata and the one owner-bound job log use authenticated, idempotent GitHub reads.
# The operation exposed in a refusal comes only from the repository routes below.
_GH_ROUTE = re.compile(
    r'(?:git/ref/heads/main|actions/runs|actions/runs/[1-9][0-9]*(?:/(?:artifacts|jobs))?'
    r'|actions/workflows/[1-9][0-9]*(?:/runs)?|actions/jobs/[1-9][0-9]*/logs'
    r'|actions/variables/(?:SCAN_PROVIDER_HOLD|SNOTEL_SMS_NRCS_CLEARANCE))')
_GH_BYTES = 8 * 1024**2
_GH_PAGE = 50


class GitHubReadError(ValueError):
    def __init__(self, operation, reason, page=1, attempt=1, status=0):
        super().__init__('GitHub admission read')
        self.detail = dict(github_operation=operation, github_read=reason,
                           github_page=page, github_attempt=attempt)
        if status:
            self.detail['github_http'] = status


def github_page(operation, query, token, page, limit):
    from tempfile import TemporaryDirectory
    deadline = time.monotonic() + 15
    with TemporaryDirectory(prefix='snotel-gh-') as directory:
        body = Path(directory) / 'response'
        for attempt in (1, 2):
            remaining = deadline - time.monotonic()
            if remaining < 0.1:
                raise GitHubReadError(operation, 'timeout', page, attempt)
            seconds = min(9, remaining)
            # Keep the bearer out of process arguments, diagnostics and the redirected
            # storage request. Only the authenticated log endpoint may redirect.
            args = ['/usr/bin/curl', '--disable', '--silent', '--globoff', '--proto', '=https',
                    '--proto-redir', '=https', '--connect-timeout', '4', '--max-time', f'{seconds:.3f}',
                    '--max-filesize', str(limit), '--header', '@-', '--output', str(body),
                    '--write-out', '%{http_code}\n%header{retry-after}']
            if operation.endswith('/logs'):
                args += ['--location', '--max-redirs', '3']
            url = 'https://api.github.com/repos/' + REPO + '/' + operation + query
            headers = ('Authorization: Bearer ' + token + '\nAccept: application/vnd.github+json\n'
                       'X-GitHub-Api-Version: 2022-11-28\n').encode()
            try:
                result = subprocess.run([*args, url], input=headers, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, timeout=seconds+1, env={'LC_ALL':'C'})
                code = result.returncode
                status_raw, _, directive = result.stdout.partition(b'\n')
                status = int(status_raw) if re.fullmatch(rb'[0-9]{3}', status_raw) else 0
            except subprocess.TimeoutExpired:
                code, status, directive = 28, 0, b''
            except OSError:
                raise GitHubReadError(operation, 'client_unavailable', page, attempt) from None
            if directive:
                raise GitHubReadError(operation, 'retry_after', page, attempt, status)
            if code == 63:
                raise GitHubReadError(operation, 'oversized', page, attempt, status)
            if code == 0 and status == 200:
                with body.open('rb') as stream:
                    data = stream.read(limit + 1)
                if len(data) > limit:
                    raise GitHubReadError(operation, 'oversized', page, attempt, status)
                return data
            transient_http = status in (500, 502, 503, 504)
            transient_transport = (status in (0,200) and code in (5,6,7,18,28,52,55,56,92))
            if attempt == 1 and (transient_http or transient_transport):
                time.sleep(0.25)
                continue
            reason = 'http' if status and status != 200 else ('timeout' if code == 28 else 'transport')
            raise GitHubReadError(operation, reason, page, attempt, status)


def github_object(operation, page, data):
    try:
        value = strict_object(data.decode('utf-8'), _GH_BYTES)
    except (ValueError, UnicodeError, RecursionError):
        raise GitHubReadError(operation, 'malformed_json', page) from None
    if not isinstance(value, dict):
        raise GitHubReadError(operation, 'invalid_response', page)
    return value


def get_github(path, token):
    from urllib.parse import parse_qsl, urlencode
    require(isinstance(token, str) and token and '\r' not in token and '\n' not in token, 'Missing job token')
    operation, _, query = path.partition('?')
    require(_GH_ROUTE.fullmatch(operation), 'Unrecognized GitHub operation')
    pairs = parse_qsl(query, strict_parsing=True)
    params = dict(pairs)
    require(len(params) == len(pairs) and set(params) <= {'per_page','status','filter','created'},
            'Unrecognized GitHub query')
    listed = 'per_page' in params
    if listed:
        require(params['per_page'] == '100', 'Unexpected GitHub inventory limit')
        params['per_page'] = str(_GH_PAGE)
    key = {'runs':'workflow_runs','jobs':'jobs','artifacts':'artifacts'}.get(operation.rsplit('/',1)[-1])
    require(listed == (key is not None), 'Unexpected GitHub inventory route')
    recent = operation == f'actions/workflows/{OPERATING_WORKFLOW_ID}/runs' and set(params) == {'per_page'}
    total = None
    rows, seen = [], set()
    remaining = _GH_BYTES
    for page in (1, 2):
        if listed:
            params['page'] = str(page)
        if remaining <= 0:
            raise GitHubReadError(operation, 'oversized', page)
        data = github_page(operation, ('?' + urlencode(params)) if params else '', token, page, remaining)
        remaining -= len(data)
        if operation.endswith('/logs'):
            return data
        value = github_object(operation, page, data)
        if not listed:
            return value
        count = value.get('total_count')
        if (type(count) is not int or count < 0 or (not recent and count > 100)
                or (total is not None and count != total)):
            raise GitHubReadError(operation, 'incomplete_inventory', page)
        total = count
        # Standing admission consumes only its existing bounded recent-history window.
        # All other inventories must be complete. Moving/overlapping pages refuse.
        needed = min(total, 100)
        items = value.get(key)
        if not isinstance(items, list) or len(items) != min(_GH_PAGE, needed - len(rows)):
            raise GitHubReadError(operation, 'incomplete_inventory', page)
        for row in items:
            item_id = row.get('id') if isinstance(row, dict) else None
            if type(item_id) is not int or item_id <= 0 or item_id in seen:
                raise GitHubReadError(operation, 'inconsistent_inventory', page)
            seen.add(item_id)
        rows.extend(items)
        if len(rows) == needed:
            if page > 1:
                # A filtered run inventory can change while it is being paged.
                # Verify the opening boundary again before trusting the assembled rows.
                params['page'] = '1'
                first = github_object(operation, 1, github_page(
                    operation, '?' + urlencode(params), token, 1, _GH_BYTES))
                opening = first.get(key)
                if (first.get('total_count') != total or not isinstance(opening, list)
                        or opening != rows[:_GH_PAGE]):
                    raise GitHubReadError(operation, 'moving_inventory', 1)
            return {key:rows, 'total_count':total}
    raise GitHubReadError(operation, 'incomplete_inventory', page)



def complete(response, key):
    rows = response[key]
    require(isinstance(rows, list) and len(rows) == response['total_count'] <= 100
            and len({r['id'] for r in rows}) == len(rows), 'Incomplete GitHub listing')
    return rows


def check_history(policy, env, index, start, anchor, runs, get):
    require(anchor['id'] == policy['predecessor_run_id'] and 0 < anchor['run_number'] < policy['first_run']
            and anchor['workflow_id'] == OPERATING_WORKFLOW_ID and anchor['head_branch'] == 'main'
            and anchor['run_attempt'] == 1 and anchor['status'] == 'completed', 'Predecessor run')
    require(utc(anchor['created_at']) < start, 'Predecessor chronology')
    if anchor['conclusion'] != 'success':
        require(policy['event'] == 'workflow_dispatch' and anchor['id'] == ACCOUNTED_R9
                and anchor['run_number'] == 2 and anchor['conclusion'] == 'failure', 'Unresolved prior spend')
    require(int(env['GITHUB_RUN_NUMBER'])-anchor['run_number'] < 100, 'Run-history bound')
    by_number = {r['run_number']: r for r in runs}
    require(set(by_number) == set(range(anchor['run_number'], int(env['GITHUB_RUN_NUMBER'])+1))
            and len(runs) == len(by_number) and by_number.get(anchor['run_number']) == anchor,
            'Incomplete or competing run history')
    # A disabled cron still receives a run number. A separately frozen manual
    # grant may bridge only positively proven all-skipped jobs since its anchor.
    for number in range(anchor['run_number']+1, policy['first_run']):
        run = by_number[number]
        require(policy['event'] == 'workflow_dispatch' and run['event'] == 'schedule'
                and run['workflow_id'] == OPERATING_WORKFLOW_ID and run['head_branch'] == 'main'
                and run['run_attempt'] == 1 and run['status'] == 'completed' and run['conclusion'] == 'skipped',
                'Intervening spend unresolved')
        jobs = complete(get(f"actions/runs/{run['id']}/jobs?filter=all&per_page=100"), 'jobs')
        require(len(jobs) == 2 and {j['name'] for j in jobs} == {'prepare-candidate','publish-to-main'}
                and all(j['run_attempt'] == 1 and j['conclusion'] == 'skipped' and
                        not any(s['conclusion'] != 'skipped' for s in j['steps']) for j in jobs),
                'No-spend proof missing')
    for offset in range(index+1):
        run = by_number[policy['first_run']+offset]
        day_start = start - timedelta(days=index-offset)
        require(run['workflow_id'] == OPERATING_WORKFLOW_ID and run['head_branch'] == 'main'
                and run['event'] == policy['event'] and run['run_attempt'] == 1
                and day_start <= utc(run['created_at']) < day_start+SLOT_LENGTH, 'Duplicate or mistimed run')
        if offset == index:
            require(str(run['id']) == env['GITHUB_RUN_ID'] and run['head_sha'] == env['GITHUB_SHA']
                    and run['status'] == 'in_progress', 'Current hosted run')
        else:
            require(run['status'] == 'completed' and run['conclusion'] == 'success', 'Ambiguous earlier slot')


def require_delivered(run, get):
    jobs = complete(get(f"actions/runs/{run['id']}/jobs?filter=all&per_page=100"), 'jobs')
    publishers = [j for j in jobs if j['name'] == 'publish-to-main' and j['run_attempt'] == 1]
    require(len(publishers) == 1 and publishers[0]['conclusion'] == 'success' and
            any(step['name'] == 'Authenticate committed delivery independently' and step['conclusion'] == 'success'
                for step in publishers[0]['steps']), 'Previous run lacked committed acknowledgment')


def confirm_reviewed_zero_spend(receipt, run, prep, first_start, get):
    # One owner-reviewed original job. Read its authenticated log only while
    # bridging the initial predecessor. Normal rolling deliveries need no logs.
    require((run['id'], run['head_sha'], prep['id']) ==
            (receipt['run_id'], receipt['source_sha'], receipt['job_id'])
            and (utc(run['created_at'])-timedelta(hours=8)).date() <
                (utc(first_start)-timedelta(hours=8)).date(), 'Out-of-scope historical refusal')
    log = get(f"actions/jobs/{prep['id']}/logs")
    require(isinstance(log, bytes) and hashlib.sha256(log).hexdigest() == receipt['log_sha256'],
            'Original prepare log mismatch')
    summaries = [strict_object(line.split(b' ', 1)[1].decode(), 2048) for line in log.splitlines()
                 if re.match(rb'^\d{4}-\d\d-\d\dT[0-9:.]+Z \{', line) and b'"failure_phase"' in line]
    require(len(summaries) == 1, 'Missing or conflicting child accounting')
    row = summaries[0]
    require(row['status'] == 'HELD' and row['candidate_ready'] is False and row['synthetic'] is False
            and row['failure_phase'] == 'station_acquisition' and row['error_type'] == 'ValueError'
            and row['child_exit'] == 2 and row['supervision_reason'] is None
            and all(type(row[k]) is int and row[k] == 0 for k in
                    ('attempts', 'consumed_body_bytes', 'completed_stations')), 'Unresolved historical spending')
    require(not complete(get(f"actions/runs/{run['id']}/artifacts?per_page=100"), 'artifacts'),
            'Unexpected historical artifacts')


TERMINAL = 'SNOTEL_TERMINAL_V1 '


def transfer_totals(rows):
    # This allowlist applies before printing any child-supplied values.
    from soil_network_workflow import LOCAL_REJECTIONS
    kinds = {'valid', 'valid_empty', 'http_failure', 'unvalidated', 'incomplete', 'reserved',
             'retry_after', 'provider_hold', 'unknown_directive', 'invalid_payload', 'provider_payload_error',
             'transport_failure', *LOCAL_REJECTIONS.values()}
    require(type(rows) is list and len(rows) <= LIMITS['attempts'], 'Terminal attempt bound')
    total = 0
    for row in rows:
        require(type(row) is list and len(row) == 5, 'Terminal row shape')
        status, size, complete_body, kind, until = row
        require((status is None or type(status) is int and 100 <= status <= 599)
                and (size is None or type(size) is int and 0 <= size <= LIMITS['station_bytes'])
                and type(complete_body) is bool and isinstance(kind, str) and kind in kinds
                and (until is None if kind != 'retry_after' else type(until) is int and 0 <= until <= 253402300799),
                'Invalid terminal classification')
        if size is None:
            total = None
        elif total is not None:
            total += size
    return total


def terminal_record(result, grant, run_id):
    observed = result['observed_prefix_bytes']
    require(type(observed) is int and 0 <= observed <= LIMITS['total_bytes'], 'Invalid observed byte count')
    rows = result['terminal_transfers']
    measured = transfer_totals(rows)
    require(len(rows) == result['attempts'] and measured == result['consumed_body_bytes']
            and (measured is None or measured == observed),
            'Incomplete transfer accounting')
    # The public log omits roster order. Group station outcomes before
    # the single optional transfer-stopping outcome.
    from soil_network_workflow import LOCAL_REJECTIONS
    station_kinds = {'valid', 'valid_empty', *LOCAL_REJECTIONS.values()}
    require(all(row[3] in station_kinds for row in rows[:-1]), 'Transfer followed a stopping outcome')
    rows = sorted(rows, key=lambda row: (row[3] not in station_kinds, json.dumps(row)))
    return dict(run=run_id, attempt=1, source=grant['source_sha'],
                policy=grant['policy_sha256'], cutoff=grant['cutoff'], rows=rows,
                bytes=measured, observed=observed, outcome='ready' if result['candidate_ready'] else 'held')


def accounted_failure(log, run, policy_digest, start):
    require(isinstance(log, bytes), 'Missing authenticated preparation log')
    lines = [line.split(b' ', 1)[1] for line in log.splitlines()
             if re.match(rb'^\d{4}-\d\d-\d\dT[0-9:.]+Z ', line)]
    day = (utc(run['created_at']) - timedelta(hours=8)).date()
    require(day < (start - timedelta(hours=8)).date(), 'SNOTEL budget day spent')
    records = [strict_object(x[len(TERMINAL):].decode(), 8192) for x in lines if x.startswith(TERMINAL.encode())]
    require(len(records) == 1, 'Missing or conflicting terminal spending receipt')
    rec = records[0]
    require(set(rec) == {'run','attempt','source','policy','cutoff','rows','outcome','bytes','observed'}
            and type(rec['run']) is int and type(rec['attempt']) is int
            and (rec['run'],rec['attempt'],rec['source'],rec['policy'],rec['cutoff'],rec['outcome']) ==
            (run['id'],1,run['head_sha'],policy_digest,(day-timedelta(days=1)).isoformat(),'held'),
            'Unbound terminal spending receipt')
    rows = rec['rows']
    require(transfer_totals(rows) == rec['bytes'] and type(rec['bytes']) is int and rows
            and type(rec['observed']) is int and rec['observed'] == rec['bytes'] <= LIMITS['total_bytes'],
            'Unknown terminal spending')
    from soil_network_workflow import LOCAL_REJECTIONS
    for index,(status,size,complete_body,kind,until) in enumerate(rows):
        require(complete_body and size is not None, 'Incomplete provider response')
        if kind in {'valid', 'valid_empty', *LOCAL_REJECTIONS.values()}:
            require(status == 200 and size > 0, 'Inconsistent scientific outcome')
        else:
            require(index == len(rows)-1 and
                    ((kind == 'http_failure' and status in (500,502,503,504) and size > 0)
                     or (kind == 'retry_after' and type(status) is int and status not in (401,403) and 200 <= status < 600
                         and not 300 <= status < 400 and size > 0 and until <= start.timestamp())),
                    'Outstanding or unknown provider restriction')
    return day


def take_control_reader():
    # Remove the environment secret before Git, history checks or the acquisition child.
    token = os.environ.pop('SNOTEL_SMS_CONTROL_READ_TOKEN', '')
    allowed = ('actions/variables/SCAN_PROVIDER_HOLD',
               'actions/variables/SNOTEL_SMS_NRCS_CLEARANCE')

    def read(path):
        require(path in allowed and token, 'Current control reader unavailable')
        return get_github(path, token)

    return read


def check_current_disposition_controls(get, digest):
    # Read at the gate and immediately before consuming its short-lived grant.
    # A missing, unreadable or contradictory control cannot supply clearance.
    for name, expected in (('SCAN_PROVIDER_HOLD','false'),
                           ('SNOTEL_SMS_NRCS_CLEARANCE','schedule/standing/'+digest)):
        control = get('actions/variables/'+name)
        require(control.get('name') == name and control.get('value') == expected,
                'Current restriction or standing clearance unavailable')


def historical_charge(bundle, record, run, prep, pub, log, start):
    # A separate owner-approved private standing policy selects one exact record.
    # Authenticate original witness bytes and compare the native execution identities.
    names = {'run.json','jobs.json','artifacts.json','INCIDENT.json'}
    saved = bundle['witnesses']
    require(set(saved) == names and set(record['witnesses']) == names | {'job.log'}
            and isinstance(log,bytes) and hashlib.sha256(log).hexdigest() == record['witnesses']['job.log'],
            'Missing or changed disposition witnesses')
    originals = {}
    for name in names:
        raw = saved[name]
        require(isinstance(raw,str) and hashlib.sha256(raw.encode()).hexdigest() == record['witnesses'][name],
                'Changed historical evidence')
        originals[name] = strict_object(raw, 32768)
    original = originals['run.json']
    require(all(original[k] == v for k,v in run.items())
            and original['repository']['full_name'] == record['repository'] == REPO
            and original['path'] == record['workflow'] == WORKFLOW
            and (run['id'],run['run_number'],run['run_attempt'],run['head_sha'],run['workflow_id']) ==
                (record['run'],record['number'],record['attempt'],record['source'],record['workflow_id'])
            and run['event'] == 'workflow_dispatch' and run['run_attempt'] == 1,
            'Wrong historical disposition execution')
    original_jobs = complete(originals['jobs.json'],'jobs')
    require(len(original_jobs) == 2 and len({j['name'] for j in original_jobs}) == 2
            and originals['artifacts.json'] == {'total_count':0,'artifacts':[]}, 'Historical terminal inventory')
    for job in (prep,pub):
        matches = [j for j in original_jobs if j['name'] == job['name']]
        require(len(matches) == 1 and all(matches[0][k] == job[k] for k in
                ('id','run_id','head_sha','head_branch','run_attempt','status','conclusion','steps')),
                'Historical job or step mismatch')
    incident = originals['INCIDENT.json']
    require(record['scope'] == 'offline_single_incident' and record['residual_uncertainty'] == 'accepted_for_proposal_only'
            and record['directive'] == 'UNKNOWN' and record['directive_expiry'] is None
            and incident['policy_sha256'] == record['incumbent_policy_sha256']
            and incident['original_log_sha256'] == record['witnesses']['job.log']
            and incident['disposition'] == 'SPENT_UNRESOLVED_PROVIDER_DIRECTIVE'
            and prep['id'] == record['job'], 'Unbound original incident')
    require(not any(line.partition(b' ')[2].startswith(TERMINAL.encode()) for line in log.splitlines()),
            'Native terminal evidence must follow ordinary restriction accounting')
    summaries = [strict_object(line.split(b' ',1)[1].decode(),2048) for line in log.splitlines()
                 if re.match(rb'^\d{4}-\d\d-\d\dT[0-9:.]+Z \{',line) and b'"failure_phase"' in line]
    require(len(summaries) == 1 and summaries[0] == incident['reported'], 'Ambiguous original summary')
    row = summaries[0]
    require(row['status'] == 'HELD' and row['failure_phase'] == 'station_capture_validation'
            and row['child_exit'] == 2 and row['supervision_reason'] is None and row['candidate_ready'] is False
            and row['synthetic'] is False and all(type(row[k]) is int for k in
                ('attempts','completed_stations','consumed_body_bytes'))
            and (row['attempts'], row['consumed_body_bytes'], row['completed_stations']) ==
                (record['charged_attempts'],record['measured_bytes'],record['validated_stations'])
            and 0 < row['attempts'] <= LIMITS['attempts'] and 0 <= row['consumed_body_bytes'] <= LIMITS['total_bytes'],
            'Historical spending mismatch')
    day = (utc(run['created_at']) - timedelta(hours=8)).date()
    require(day.isoformat() == record['spent_day'] == incident['budget_day']
            and day < (start - timedelta(hours=8)).date(), 'SNOTEL budget day spent')
    return day


def term_deliveries(reader, policy, env, anchor, rows, start, end, get, *, rolling=False, policy_digest=None):
    """Account for every actual run since the owner-selected successful delivery."""
    current_number = int(env['GITHUB_RUN_NUMBER'])
    ordered = sorted(rows, key=lambda r: r['run_number'])
    require(1 < len(ordered) <= 100 and ordered[0] == anchor
            and 0 < current_number - anchor['run_number'] < 100
            and [r['run_number'] for r in ordered] == list(range(anchor['run_number'], current_number+1)), 'Incomplete term history')
    current = ordered[-1]
    require(anchor['id'] == policy['predecessor_run_id'] and anchor['conclusion'] == 'success'
            and (utc(anchor['created_at']) < utc(policy['first_start_utc']) or rolling), 'Wrong term anchor')
    require(str(current['id']) == env['GITHUB_RUN_ID'] and current['head_sha'] == env['GITHUB_SHA']
            and current['status'] == 'in_progress' and current['event'] == env['GITHUB_EVENT_NAME'] and (current['event'] == 'schedule' or policy['version'] == STANDING)
            and start <= utc(current['created_at']) < end, 'Wrong or late current run')
    deliveries = []
    active_workflow = reader.git(['rev-parse', env['GITHUB_SHA']+':'+WORKFLOW]).decode().strip()
    created = [utc(r['created_at']) for r in ordered]
    require(created == sorted(created), 'Out-of-order term history')
    prep_names = ['Set up job','Validate explicit modes','Check out exact source event',
                  'Qualify this runner offline before provider admission',TERM_STEP,BUILD_STEP,UPLOAD_STEP,
                  'Post Check out exact source event','Complete job']
    pub_names = ['Set up job','Record publisher job start','Check out candidate source event',
                 'Download closed candidate','Check finite publication admission',
                 'Publish through the unchanged shared owner','Authenticate committed delivery independently',
                 'Post Check out candidate source event','Complete job']
    def graph(job, names, conclusions):
        steps = job['steps']
        return ([s['name'] for s in steps] == names
                and [s['number'] for s in steps] == sorted({s['number'] for s in steps})
                and all(s['status'] == 'completed' for s in steps)
                and [s['conclusion'] for s in steps] == conclusions)
    old_pins = policy.get('prior_gate_source', [])
    old_pins = old_pins if isinstance(old_pins, list) else [old_pins]
    prior_workflows = set()
    if not rolling:
        for pin in old_pins:
            reader.git(['merge-base', '--is-ancestor', pin, policy['reviewed_head']])
            prior_workflows.add(reader.git(['rev-parse', pin+':'+WORKFLOW]).decode().strip())
    bundle = policy.get('historical_disposition')
    record = strict_object(bundle['record'], 4096) if bundle else None
    reconciled = False
    charged_days = set()
    term_days = set()
    for run in ordered:
        if policy['version'] != STANDING and run['id'] != anchor['id'] and utc(run['created_at']) >= utc(policy['first_start_utc']):
            operating_date = (utc(run['created_at']) - timedelta(hours=8)).date()
            require(operating_date not in term_days, 'Duplicate term opportunity')
            term_days.add(operating_date)
        require(run['workflow_id'] == OPERATING_WORKFLOW_ID and run['head_branch'] == 'main'
                and run['run_attempt'] == 1 and run['event'] in ('schedule','workflow_dispatch'),
                'Unexpected term run')
        if run is current:
            break
        require(run['status'] == 'completed', 'Unfinished prior run')
        source = reader.commit(run['head_sha'])
        reader.git(['merge-base','--is-ancestor',source,env['GITHUB_SHA']])
        workflow = reader.git(['rev-parse',source+':'+WORKFLOW]).decode().strip()
        pre_queue = workflow == PRE_QUEUE_WORKFLOW and utc(run['created_at']) < utc(policy['first_start_utc'])
        incumbent = workflow == active_workflow
        reviewed_workflow = incumbent or workflow in prior_workflows
        paths = operating_paths() if incumbent else historical_operating_paths()
        require(reviewed_workflow or workflow == COMMISSIONING_WORKFLOW or pre_queue, 'Unknown prior workflow')
        jobs = complete(get(f"actions/runs/{run['id']}/jobs?filter=all&per_page=100"), 'jobs')
        named = {j['name']:j for j in jobs}
        require(len(jobs) == 2 and set(named) == {'prepare-candidate','publish-to-main'}
                and all(j['status'] == 'completed' and j['run_attempt'] == 1 and j['run_id'] == run['id']
                        and j['head_sha'] == source and j['head_branch'] == 'main' for j in jobs),
                'Incomplete predecessor jobs')
        prep, pub = named['prepare-candidate'], named['publish-to-main']
        if run['id'] != anchor['id'] and pub['conclusion'] == 'skipped' and pub['steps'] == []:
            if (policy['version'] == STANDING and reviewed_workflow and prep['conclusion'] == run['conclusion'] == 'failure'
                    and graph(prep, prep_names, ['success']*5 + ['failure','skipped','success','success'])
                    and (policy.get('reviewed_zero_spend') or {}).get('run_id') != run['id']):
                require(not complete(get(f"actions/runs/{run['id']}/artifacts?per_page=100"), 'artifacts'),
                        'Unexpected failed acquisition artifact')
                if record and run['id'] == record['run']:
                    # Exact historical source and live jobs are authenticated below.
                    log = get(f"actions/jobs/{prep['id']}/logs")
                    charged = historical_charge(bundle, record, run, prep, pub, log, start)
                    reconciled = True
                else:
                    trusted = policy['reviewed_head']
                    try:
                        reader.git(['merge-base','--is-ancestor',trusted,source])
                        reader.git(['diff','--quiet',trusted,source,'--',*operating_paths()])
                    except (ValueError, subprocess.CalledProcessError) as exc:
                        raise ValueError('Failed acquisition lacks authenticated terminal source') from exc
                    charged = accounted_failure(get(f"actions/jobs/{prep['id']}/logs"), run, policy_digest, start)
                require(charged not in charged_days, 'Duplicate historical spending')
                charged_days.add(charged)
                continue
            require(run['event'] == 'schedule' or (policy['version'] == STANDING and incumbent), 'Unresolved manual spend')
            if prep['conclusion'] == 'skipped' and run['conclusion'] in ('skipped','success') and prep['steps'] == []:
                continue
            # Only the reviewed term workflow has this separate, provider-free gate.
            reviewed = PRE_QUEUE_SOURCE if pre_queue else policy['reviewed_head']
            receipt = policy.get('reviewed_zero_spend') if policy['version'] == STANDING and not rolling else None
            if (receipt and not pre_queue and source != reviewed
                    and utc(run['created_at']) < utc(policy['first_start_utc'])
                    and reader.git(['merge-base', source, reviewed]).decode().strip() == source):
                # A refusal on the previous source must validate against that
                # explicitly approved closure, even after the repair is merged.
                reviewed = receipt['source_sha']
            # A source rebind can preserve an earlier, fully authenticated gate refusal.
            # Only the exact provider-free failure graph may use the former closure.
            previous = None
            for failure, field in ((3, 'prior_qualification_source'), (4, 'prior_gate_source')):
                outcomes = ['success'] * failure + ['failure'] + ['skipped'] * (6 - failure) + ['success'] * 2
                if graph(prep, prep_names, outcomes):
                    previous = policy.get(field)
                    break
            if (previous and not rolling and not pre_queue and reviewed_workflow
                    and utc(run['created_at']) >= utc(policy['first_start_utc'])
                    and run['conclusion'] == prep['conclusion'] == 'failure'
                    and reader.git(['merge-base',source,reviewed]).decode().strip() != reviewed):
                # Select a reviewed ancestral closure for this exact skipped-build graph.
                # A pin for one gate version cannot attest different executable bytes.
                pins = previous if isinstance(previous, list) else [previous]
                for pin in pins:
                    reader.git(['merge-base','--is-ancestor',pin,reviewed])
                for pin in pins:
                    if (reader.git(['merge-base',pin,source]).decode().strip() == pin
                            and not reader.git(['diff','--name-only',pin,source,'--',*paths])):
                        reviewed = pin
                        break
                else:
                    raise ValueError('Unreviewed prior refusal source')
                require(not complete(get(f"actions/runs/{run['id']}/artifacts?per_page=100"), 'artifacts'),
                        'Unexpected prior gate artifacts')
            reader.git(['diff','--quiet',reviewed,source,'--',*paths])
            if receipt and run['id'] == receipt['run_id']:
                require(reviewed_workflow and prep['conclusion'] == run['conclusion'] == 'failure'
                        and graph(prep, prep_names, ['success']*5 + ['failure','skipped','success','success']),
                        'Unexpected reviewed prepare graph')
                confirm_reviewed_zero_spend(receipt, run, prep, policy['first_start_utc'], get)
                continue
            if policy['version'] == STANDING and reviewed_workflow and prep['conclusion'] == run['conclusion'] == 'failure':
                # A reviewed provider-free step failed before the only builder.
                # GitHub may omit checkout cleanup if checkout never ran.
                for failed in range(1, 5):
                    prefix = ['success'] * failed + ['failure'] + ['skipped'] * (6 - failed)
                    if (graph(prep, prep_names, prefix + ['success', 'success'])
                            or graph(prep, prep_names[:-2] + prep_names[-1:], prefix + ['success'])):
                        break
                else:
                    raise ValueError('Ambiguous term spending')
                continue
            if (policy['version'] == STANDING and reviewed_workflow
                    and prep['conclusion'] == run['conclusion'] == 'success'
                    and graph(prep, prep_names, ['success']*5 + ['skipped']*2 + ['success']*2)):
                continue  # The gate suppressed an already delivered cutoff.
            require((reviewed_workflow or pre_queue) and prep['conclusion'] == run['conclusion'] == 'failure'
                    and any(graph(prep, prep_names, ['success']*i + ['failure'] + ['skipped']*(6-i)
                                  + ['success','success']) for i in (3, 4)),
                    'Ambiguous term spending')
            continue
        require(run['conclusion'] == prep['conclusion'] == pub['conclusion'] == 'success',
                'Ambiguous predecessor spending')
        expected = [name for name in prep_names if name != TERM_STEP or reviewed_workflow or pre_queue]
        standing_delivery = policy['version'] == STANDING and incumbent and (rolling or run['id'] != anchor['id'])
        skip_gate = run['event'] == 'workflow_dispatch' and not standing_delivery
        outcomes = ['skipped' if name == TERM_STEP and skip_gate else 'success' for name in expected]
        require(graph(prep, expected, outcomes) and graph(pub, pub_names, ['success']*len(pub_names)),
                'Incomplete acknowledged delivery')
        published = next(s for s in pub['steps'] if s['name'] == 'Publish through the unchanged shared owner')
        day = (utc(run['created_at']) - timedelta(hours=8, days=1)).date()
        if run['id'] != anchor['id']:
            require((run['event'] == 'schedule' or policy['version'] == STANDING) and incumbent, 'Unapproved term acquisition')
            reader.git(['diff','--quiet',policy['reviewed_head'],source,'--',*paths])
            _, prior_start, prior_end, _ = slot(policy, env, utc(run['created_at']))
            require(prior_start < start and utc(published['completed_at']) <= prior_end
                    and day > deliveries[-1][0], 'Duplicate or out-of-term acquisition')
        require(day + timedelta(days=1) not in charged_days, 'Duplicate historical delivery spending')
        charged_days.add(day + timedelta(days=1))
        deliveries.append((day, source, utc(published['started_at']), utc(published['completed_at'])))
    require(record is None or reconciled or (rolling and record['number'] < anchor['run_number']),
            'Historical disposition lacks an authenticated spent event')
    return deliveries


def operating_paths():
    import soil_network_workflow as w
    return (WORKFLOW, w.SNOTEL_CATALOG, *w.SNOTEL_SOURCES, 'scripts/snotel_first_run.py',
            'scripts/soil_moisture/__init__.py')


def historical_operating_paths():
    # These files actually executed under the retired hosted qualification step.
    return (*operating_paths(),
            'tests/soil_moisture/test_snotel_origin.py', 'tests/soil_moisture/test_snotel_successor.py',
            'tests/soil_moisture/test_snotel_first_run.py', 'tests/soil_moisture/test_snotel_workflow.py',
            'tests/soil_moisture/test_snotel_snapshot.py', 'tests/soil_moisture/test_snotel_transport.py')


def check_product_lineage(reader, policy, source, index, cutoff, deliveries=None):
    import soil_network_workflow as w
    anchor = policy['predecessor_commit']
    reader.git(['merge-base', '--is-ancestor', anchor, source])
    reader.git(['merge-base', '--is-ancestor', policy['reviewed_head'], source])
    reader.git(['diff', '--quiet', policy['reviewed_head'], source, '--', *operating_paths()])
    bound = 1 if policy['version'] == STANDING else (policy['slots'] if deliveries is not None else 7)
    commits = reader.git(['log', '--first-parent', '--format=%H', f'--max-count={bound + 1}',
                          anchor+'..'+source, '--', *w.ss.PATHS]).decode().splitlines()
    require(len(commits) <= bound, 'Product history exceeds term')
    if deliveries is not None:
        require(len(commits)+1 == len(deliveries), 'Unmatched delivery or product change')
        for commit, (day, run_source, begin, finish) in zip([anchor, *reversed(commits)], deliveries):
            reader.git(['merge-base','--is-ancestor',run_source,commit+'^'])
            parents = reader.git(['show','-s','--format=%P',commit]).split()
            changed = reader.git(['diff','--name-only',commit+'^',commit]).decode().splitlines()
            stamp = int(reader.git(['show','-s','--format=%ct',commit]))
            require(len(parents) == 1 and set(changed) == set(w.ss.PATHS) and (day < cutoff or (policy['version'] == STANDING and day == cutoff))
                    and begin.timestamp() <= stamp <= finish.timestamp(),
                    'Wrong acknowledged publication')
        index = len(commits)
    require(len(commits) == index, 'Unexpected predecessor product history')
    files, binding = reader.product(anchor)
    require(binding['generation'] == policy['predecessor_generation'], 'Approved predecessor generation')
    if deliveries is not None:
        require(json.loads(files[w.ss.PATHS[1]])['end'] == str(deliveries[0][0]), 'Wrong anchor source day')
    for n, commit in enumerate(reversed(commits)):
        child, _ = reader.product(commit)
        require(w.sp.classify(child, files)['decision'] == 'publish' and
                json.loads(child[w.ss.PATHS[1]])['end'] == str(deliveries[n+1][0] if deliveries is not None else cutoff-timedelta(days=index-n)),
                'Broken daily predecessor chain')
        files = child
    actual, current = reader.product(source)
    last = json.loads(actual[w.ss.PATHS[1]])['end']
    require(actual == files and (last < str(cutoff) or (policy['version'] == STANDING and last == str(cutoff))),
            'Changed predecessor or already queried cutoff')
    return current


def term_nonconflict(reader, run_id, get, reviewed):
    def workflow_source(spec):
        return reader.git(['show', spec]).decode()

    seen = set()
    for workflow in sorted(SHARED_WORKFLOWS):
        for state in ('queued', 'pending', 'waiting', 'requested', 'in_progress'):
            path = f'actions/workflows/{workflow}/runs?per_page=100&status={state}'
            for run in complete(get(path), 'workflow_runs'):
                require(run['workflow_id'] == workflow and run['status'] == state
                        and run['id'] not in seen, 'Inconsistent shared inventory')
                seen.add(run['id'])
                if run['id'] == run_id:
                    continue
                if state != 'in_progress' and queued_under_lock(run, workflow_source, reviewed):
                    continue
                jobs = complete(get(f"actions/runs/{run['id']}/jobs?filter=all&per_page=100"), 'jobs')
                require(jobs and all(j['run_id'] == run['id'] and j['head_sha'] == run['head_sha']
                        and j['run_attempt'] == run['run_attempt'] for j in jobs), 'Unknown peer jobs')
                prep = [j for j in jobs if j['name'] == 'prepare-candidate']
                require(len(prep) == 1 and all(j['status'] == 'completed' or j['name'] in
                        ('prepare-candidate','publish-to-main') for j in jobs), 'Unknown peer preparation')
                if prep[0]['status'] in ('queued', 'pending', 'waiting') and queued_under_lock(run, workflow_source, reviewed):
                    continue
                require(prep[0]['status'] == 'completed' and prep[0]['conclusion'] in ('success','skipped'),
                        'Shared NRCS preparation active or unresolved')


def require_enabled(get):
    require(get(f'actions/workflows/{OPERATING_WORKFLOW_ID}')['state'] == 'active', 'Scheduled authority revoked')


def standing_history(policy, reader, source, current_number, digest, get, phase):
    import soil_network_workflow as w
    # The first page is intentionally bounded. The complete sequence from the
    # authenticated publication through this run must fit on it.
    page = get(f'actions/workflows/{OPERATING_WORKFLOW_ID}/runs?per_page=100')
    rows = page['workflow_runs']
    require(len(rows) == min(100,page['total_count']) and len({r['id'] for r in rows}) == len(rows),
            'Incomplete recent run page')
    require(rows and any(r['run_number'] == current_number for r in rows), 'Missing standing opportunity')
    if phase != 'publish':
        def workflow_source(spec):
            return reader.git(['show', spec]).decode()
        require(all(r['workflow_id'] == OPERATING_WORKFLOW_ID and r['status'] in ('queued','pending','waiting','requested')
                    and queued_under_lock(r, workflow_source, policy['reviewed_head'])
                    for r in rows if r['run_number'] > current_number), 'Superseded standing opportunity')
    commit = reader.git(['log','-1','--first-parent','--format=%H',source,'--',*w.ss.PATHS]).decode().strip()
    reader.commit(commit)
    run_id = policy['predecessor_run_id']
    if commit != policy['predecessor_commit']:
        reader.git(['merge-base','--is-ancestor',policy['predecessor_commit'],commit+'^'])
        subject = reader.git(['show','-s','--format=%s',commit]).decode().strip()
        match = re.fullmatch(r'Update SNOTEL current-WY SMS product \(run ([1-9][0-9]*)\) '+digest,subject)
        require(match, 'Unbound rolling product')
        run_id = int(match[1])
    anchor = get(f'actions/runs/{run_id}')
    require(anchor['id'] == run_id and anchor['run_number'] < current_number, 'Wrong standing anchor')
    if commit != policy['predecessor_commit']:
        require(anchor['event'] in ('schedule','workflow_dispatch') and utc(anchor['created_at']) >= utc(policy['first_start_utc']),
                'Unexpected rolling delivery')
        reader.git(['merge-base','--is-ancestor',policy['reviewed_head'],anchor['head_sha']])
        reader.git(['diff','--quiet',policy['reviewed_head'],anchor['head_sha'],'--',*operating_paths()])
        parent,_ = reader.product(reader.git(
            ['rev-parse',commit+'^']).decode().strip())
        child,binding = reader.product(commit)
        require(w.sp.classify(child,parent)['decision'] == 'publish', 'Invalid rolling product parent')
        policy = dict(policy,predecessor_commit=commit,predecessor_generation=binding['generation'],
                      predecessor_run_id=run_id)
    return policy,anchor,[r for r in rows if anchor['run_number'] <= r['run_number'] <= current_number]


def admit_successor(env, phase, raw, reader, get, clock, *, get_control=None):
    policy = read_policy(raw)
    checks_started = clock()
    index, start, end, cutoff = slot(policy, env, checks_started)
    require(env.get('PROVIDER_HOLD') == 'false', 'Shared-provider status or GitHub access unknown')
    image = platform.freedesktop_os_release()
    require(image.get('ID') == 'ubuntu' and image.get('VERSION_ID') == '24.04'
            and platform.system() == 'Linux' and sys.version_info[:2] == (3, 12)
            and (policy['python_version'] == platform.python_version() or
                 (policy['event'] == 'workflow_dispatch' and policy['python_version'] == '3.12.x')),
            'Qualified Ubuntu Python runtime')
    source = env['GITHUB_SHA']
    require(not reader.test_stub and reader.git(['rev-parse','HEAD']).decode().strip() == source,
            'Actual event checkout required')
    standing = policy['version'] == STANDING
    term = standing or policy['version'] == TERM_VERSION
    digest = hashlib.sha256(raw.encode()).hexdigest()
    if term:
        require(env.get('NRCS_CLEARANCE') == ('schedule/standing/' if standing else 'schedule/term/')+digest, 'Term revoked or clearance mismatch')
    else:
        current = check_product_lineage(reader, policy, source, index, cutoff)
        # A fresh scoped clearance binds this exact policy, run, and observed prior.
        # The owner installs it only after confirming shared capacity and backoff.
        clearance = f"{policy['event']}/{digest}/{env['GITHUB_RUN_NUMBER']}/{cutoff}/{current['generation']}"
        parts = env.get('NRCS_CLEARANCE', '').rsplit('/', 2)
        require(len(parts) == 3 and parts[0] == clearance, 'Fresh slot clearance missing')
        issued, expires = utc(parts[1]), utc(parts[2])
        require(start-timedelta(minutes=30) <= issued <= clock() < expires == end
                and (phase != 'prepare' or (clock()-issued).total_seconds() <= 1800), 'Clearance validity')
    bootstrap_run = policy['predecessor_run_id']
    if standing:
        policy,anchor,runs = standing_history(policy,reader,source,int(env['GITHUB_RUN_NUMBER']),digest,get,phase)
    else:
        anchor = get(f"actions/runs/{policy['predecessor_run_id']}")
        since = utc(anchor['created_at']).strftime('%Y-%m-%d')
        rows = complete(get(f'actions/workflows/{OPERATING_WORKFLOW_ID}/runs?created=%3E%3D{since}&per_page=100'), 'workflow_runs')
        runs = [row for row in rows if row['run_number'] >= anchor['run_number']]
    # Run-detail responses can include additional keys absent from list entries.
    anchor_fields = ('id','run_number','run_attempt','workflow_id','head_branch','status','conclusion','head_sha','created_at','event')
    def compact(row):
        return {key: row[key] for key in anchor_fields}
    if term:
        deliveries = term_deliveries(reader, policy, env, compact(anchor), [compact(row) for row in runs], start, end, get,
                                     rolling=standing and anchor['id'] != bootstrap_run, policy_digest=digest)
        current = check_product_lineage(reader, policy, source, index, cutoff, deliveries)
    else:
        check_history(policy, env, index, start, compact(anchor), [compact(row) for row in runs], get)
        for row in runs:
            if row['status'] == 'completed' and row['conclusion'] == 'success':
                require_delivered(row, get)
        if policy['event'] == 'schedule':
            for row in runs:
                reader.git(['diff','--quiet',row['head_sha'],source,'--', *operating_paths()])
    if term:
        if phase == 'prepare':
            term_nonconflict(reader, int(env['GITHUB_RUN_ID']), get, policy['reviewed_head'])
        require_enabled(get)
    elif phase == 'prepare':
        for state in ('queued','in_progress','pending','waiting','requested'):
            active = complete(get('actions/runs?status='+state+'&per_page=100'), 'workflow_runs')
            require(all(r['workflow_id'] not in SHARED_WORKFLOWS or str(r['id']) == env['GITHUB_RUN_ID']
                        for r in active), 'Shared NRCS workflow active')
    fresh = get('git/ref/heads/main')['object']['sha']
    reader.commit(fresh)
    reader.git(['merge-base','--is-ancestor',source,fresh])
    reader.git(['diff','--quiet',source,fresh,'--', *operating_paths(), 'docs/data/snotel-sms'])
    if 'historical_disposition' in policy:
        require(get_control is not None, 'Current control reader unavailable')
        check_current_disposition_controls(get_control, digest)
    now = clock()
    if 'historical_disposition' in policy:
        require(0 <= (now-checks_started).total_seconds() <= 60, 'Stale disposition admission checks')
    require((end-now).total_seconds() >= (5400 if phase == 'prepare' else 1500), 'Remaining slot headroom')
    elapsed = now.timestamp() - int(env['SNOTEL_JOB_STARTED'])
    # Leave the owned child its full preflight/acquisition/finalization, plus upload.
    prep_reserve = 300 + LIMITS['total_seconds'] + LIMITS['finalization_seconds'] + 180
    require(0 <= elapsed <= (3600-prep_reserve if phase == 'prepare' else 900-600),
            'Remaining hosted job headroom')
    if standing and deliveries[-1][0] == cutoff:
        require(phase == 'prepare', 'Duplicate publication')
        return dict(already_delivered=True)
    grant = dict(source_sha=source, catalog_sha256=policy['catalog_sha256'], roster_sha256=policy['roster_sha256'],
                 prior=current, cutoff=str(cutoff), policy_sha256=digest, window_end=end.strftime('%Y-%m-%dT%H:%M:%SZ'))
    if 'historical_disposition' in policy:
        grant['checks_started_at'] = checks_started.timestamp()
    return grant


def consume_term_admission(env, raw, path, now):
    import hashlib
    policy = read_policy(raw)
    _, _, end, cutoff = slot(policy, env, now)
    require(policy['version'] in (TERM_VERSION,STANDING) and not path.is_symlink(), 'Term admission required')
    record = json.loads(path.read_bytes())
    grant = record['grant']
    if 'historical_disposition' in policy:
        timestamp = grant.get('checks_started_at')
        require(type(timestamp) in (int,float) and 0 <= now.timestamp()-timestamp <= 60,
                'Expired or missing disposition checks')
    digest = hashlib.sha256(raw.encode()).hexdigest()
    require(env.get('NRCS_CLEARANCE') == ('schedule/standing/' if policy['version'] == STANDING else 'schedule/term/')+digest and env.get('PROVIDER_HOLD') == 'false'
            and grant['policy_sha256'] == digest and grant['source_sha'] == env['GITHUB_SHA']
            and record['run'] == env['GITHUB_RUN_ID'] and 0 <= now.timestamp()-record['admitted_at'] <= 60
            and utc(grant['window_end']) == end and str(cutoff) == grant['cutoff']
            and (end-now).total_seconds() >= 5400, 'Expired or changed term admission')
    return grant


def check_source(env):
    """Actual non-stub checkout, invoked only in the offline qualification step."""
    import soil_network_workflow as w
    reader = w.SnotelGitReader('.')
    require(not reader.test_stub, 'Actual Git reader required')
    source = env['GITHUB_SHA']; pins = reader.source(source)
    groups = w.snotel_catalog(reader, source, env['CATALOG_PIN'], env['ROSTER_PIN'], synthetic=False)
    bootstrap = env.get('SUCCESSOR') != 'true'
    prior, binding = reader.product(source, bootstrap=bootstrap)
    if bootstrap:
        require(prior is None and binding is None, 'First-product complete absence')
    proof = dict(version=1, source_sha=source, run_id=env['GITHUB_RUN_ID'], attempt=env['GITHUB_RUN_ATTEMPT'],
        catalog_sha256=env['CATALOG_PIN'], roster_sha256=env['ROSTER_PIN'],
        checked_at_utc=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        origin=reader.git(['remote','get-url','origin']).decode().strip(),
        source_files=len(pins), stations=len(groups), sensors=sum(len(g['sensor_identities']) for g in groups),
        test_stub=False, product_absent=prior is None)
    if not bootstrap:
        proof['prior'] = binding
    write(Path(env['RUNNER_TEMP'])/'snotel-real-reader-check.json', proof)
    return proof


def require_source_proof(env, grant, current):
    proof = json.loads((Path(env['RUNNER_TEMP'])/'snotel-real-reader-check.json').read_bytes())
    require(proof['source_sha'] == grant['source_sha'] and proof['run_id'] == env['GITHUB_RUN_ID']
        and proof['attempt'] == '1' and proof['test_stub'] is False
        and proof['product_absent'] is ('prior' not in grant)
        and proof.get('prior') == grant.get('prior')
        and proof['catalog_sha256'] == grant['catalog_sha256'] and proof['roster_sha256'] == grant['roster_sha256']
        and proof['stations'] == 32 and proof['sensors'] == 98
        and 0 <= (current-utc(proof['checked_at_utc'])).total_seconds() <= 300, 'Fresh actual source proof')
    return proof


def write(path, value):
    with path.open('x') as f:
        json.dump(value, f, sort_keys=True); f.write('\n'); f.flush(); os.fsync(f.fileno())


def supervise(argv, root, *, preflight_seconds=300, acquisition_seconds=1920,
              finalization_seconds=120, poll=.1):
    """Owned serial child; deadlines include close/persistence, not just HTTP.

    Marker absence cannot extend admission. A killed child's incomplete native
    reservations remain UNKNOWN; this supervisor never restarts a child.
    """
    start = time.monotonic(); phase_start = start; phase = 'preflight'
    process = None; reason = None
    with (root.parent/'prepare.stdout').open('xb') as out, (root.parent/'prepare.stderr').open('xb') as err:
        try:
            process = subprocess.Popen(argv, stdout=out, stderr=err, start_new_session=True)
            while process.poll() is None:
                current = time.monotonic()
                if phase == 'preflight' and (root/'acquisition-started.json').is_file():
                    phase = 'acquisition'; phase_start = current
                if phase == 'acquisition' and (root/'acquisition-completed.json').is_file():
                    phase = 'finalization'; phase_start = current
                limit = {'preflight': preflight_seconds, 'acquisition': acquisition_seconds,
                         'finalization': finalization_seconds}[phase]
                # Poll observation uncertainty is deducted, not added to the ceiling.
                if current-phase_start >= max(0, limit-2*poll):
                    reason = phase+'_deadline'; break
                if out.tell()+err.tell() > 1024**2:
                    reason = 'private_diagnostic_limit'; break
                time.sleep(poll)
        finally:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
            code = process.wait(timeout=10) if process is not None else None
            out.flush(); err.flush(); os.fsync(out.fileno()); os.fsync(err.fileno())
    receipt = dict(child_exit=code, reason=reason, elapsed_seconds=time.monotonic()-start,
                   phase=phase, restarted=False)
    write(root.parent/'supervision.json', receipt)
    return receipt


def scheduled_refusal(exc):
    """Identify a public source check without emitting exception text or runtime values."""
    site = 'admit-term'
    detail = exc.detail if isinstance(exc, GitHubReadError) else {}
    trace = exc.__traceback__
    while trace is not None:
        frame = trace.tb_frame
        if frame.f_globals is globals():
            name = frame.f_code.co_name
            if name not in ('main', 'require', 'utc', 'strict_object', 'unique', 'complete',
                            '<lambda>', 'get_github', 'github_page'):
                site = f'{name}:{trace.tb_lineno}'
        trace = trace.tb_next
    return dict(gate_site=site, **detail)


def main():
    get_control = take_control_reader()
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=('prepare', 'publish', 'check-source', 'admit-term'))
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.phase == 'check-source':
            proof = check_source(os.environ)
            print(json.dumps(dict(status='ACTUAL_CHECKOUT_QUALIFIED', **proof), sort_keys=True)); return 0
        current = datetime.now(timezone.utc)
        from soil_network_workflow import SnotelGitReader
        raw = os.environ.pop('SUCCESSOR_POLICY', '')
        token = os.environ.pop('GH_TOKEN', '')
        reader = SnotelGitReader('.')
        term_file = Path(os.environ['RUNNER_TEMP'])/'snotel-scheduled-admission.json'
        if args.phase == 'prepare' and read_policy(raw).get('version') in (TERM_VERSION,STANDING):
            grant = consume_term_admission(os.environ, raw, term_file, current)
            require_enabled(lambda path: get_github(path, token))
            fresh = get_github('git/ref/heads/main', token)['object']['sha']
            reader.commit(fresh)
            reader.git(['merge-base','--is-ancestor',grant['source_sha'],fresh])
            reader.git(['diff','--quiet',grant['source_sha'],fresh,'--',*operating_paths(),'docs/data/snotel-sms'])
            if 'historical_disposition' in read_policy(raw):
                check_current_disposition_controls(get_control, grant['policy_sha256'])
                grant = consume_term_admission(os.environ, raw, term_file, datetime.now(timezone.utc))
        else:
            phase = 'prepare' if args.phase == 'admit-term' else args.phase
            grant = admit_successor(os.environ, phase, raw, reader,
                                    lambda path: get_github(path, token), lambda: datetime.now(timezone.utc),
                                    get_control=get_control)
            if args.phase == 'admit-term':
                require(read_policy(raw)['version'] in (TERM_VERSION,STANDING), 'Scheduled term only')
                if grant.get('already_delivered'):
                    with open(os.environ['GITHUB_OUTPUT'],'a') as out:
                        print('already_delivered=true',file=out)
                    return 0
                write(term_file, dict(grant=grant, run=os.environ['GITHUB_RUN_ID'],
                                      admitted_at=time.time()))
                return 0
        current = datetime.now(timezone.utc)
        require(sys.platform == 'linux' and sys.version_info >= (3, 12), 'Qualified Linux Python runtime')
        if args.phase == 'publish':
            if read_policy(raw)['version'] == STANDING:
                with open(os.environ['GITHUB_ENV'],'a') as out:
                    print('SNOTEL_DELIVERY_POLICY='+grant['policy_sha256'],file=out)
            print('SNOTEL_FINITE_PUBLICATION_ADMISSION_PASS'); return 0
        require_source_proof(os.environ, grant, current)
        temp = Path(os.environ['RUNNER_TEMP']); private = temp/'snotel-private'
        require(not private.exists() and not temp.is_symlink(), 'Fresh private runner root')
        require(os.statvfs(temp).f_bavail*os.statvfs(temp).f_frsize >= 2*1024**3, 'Runner storage headroom')
        require(os.sysconf('SC_PAGE_SIZE')*os.sysconf('SC_AVPHYS_PAGES') >= 2*1024**3, 'Runner memory headroom')
        private.mkdir(mode=0o700)
        write(private/'admission.json', dict(grant=grant, run_id=os.environ['GITHUB_RUN_ID'],
            attempt=1, python=platform.python_version(), platform=platform.platform()))
        root = private/'run'
        argv = [sys.executable, '-B', 'scripts/soil_network_workflow.py', 'snotel-prepare',
                '--repo', '.', '--root', str(root), '--source-sha', grant['source_sha'],
                '--prior-commit', grant['source_sha'], '--catalog-sha256', grant['catalog_sha256'],
                '--roster-sha256', grant['roster_sha256'], '--window-end', grant['window_end'],
                '--budget-json', json.dumps(LIMITS), '--acquire', '--publish', '--release-approved']
        receipt = supervise(argv, root)
        result = json.loads((root/'result.json').read_bytes()) if (root/'result.json').is_file() else {}
        summary = {k: result.get(k) for k in ('status', 'candidate_ready', 'synthetic', 'attempts',
            'consumed_body_bytes', 'completed_stations', 'station_call_seconds', 'source_check', 'latest_measurement',
            'failure_phase', 'error_type')}
        summary.update(child_exit=receipt['child_exit'], supervision_reason=receipt['reason'])
        print(json.dumps(summary, sort_keys=True))
        if (result.get('synthetic') is False and receipt['reason'] is None and
                (receipt['child_exit'], result.get('status')) in ((0,'CANDIDATE_READY'),(2,'HELD'))):
            terminal = terminal_record(result, grant, int(os.environ['GITHUB_RUN_ID']))
            print(TERMINAL + json.dumps(terminal, separators=(',',':'), sort_keys=True))
        require(receipt['reason'] is None and receipt['child_exit'] == 0 and
                result.get('status') == 'CANDIDATE_READY' and result.get('synthetic') is False
                and result.get('completed_stations') == result.get('attempts') == 32, 'Preparation held')
        transfer = root/'transfer'
        from soil_moisture import snotel_snapshot as s
        import main_publisher as mp
        import snotel_sms_publisher as sp
        files = sp.validate_product(transfer/'candidate', candidate=True)
        product = json.loads(files[s.PATHS[1]])
        require(product['end'] == grant['cutoff'] and product['parent'] ==
                {k: v for k, v in grant['prior'].items() if k != 'commit'}, 'Successor transfer provenance')
        print(json.dumps(dict(python_version=platform.python_version(), generation=product['generation'],
                              source_cutoff=product['end'], prior_generation=product['parent']['generation'])))
        allowed = {'candidate/'+n for n in s.PATHS}|{'candidate-metadata.json'}
        require({p.relative_to(transfer).as_posix() for p in transfer.rglob('*') if p.is_file()} == allowed
                and not any(p.is_symlink() for p in transfer.rglob('*')), 'Public transfer closure')
        require(sum(p.stat().st_size for p in transfer.rglob('*') if p.is_file()) <= s.MAX_PRODUCT, 'Complete public transfer size')
        mp.validate_candidate_metadata(root=transfer/'candidate', metadata_path=transfer/'candidate-metadata.json',
            product_id=s.PRODUCT, allowlist=s.PATHS, expected_source_sha=grant['source_sha'])
        with open(os.environ['GITHUB_OUTPUT'], 'a') as f:
            f.write('candidate_ready=true\nsource_sha='+grant['source_sha']+'\n')
        return 0
    except Exception as exc:
        # Never interpolate an exception body, URL, path or provider payload.
        detail = scheduled_refusal(exc) if args.phase == 'admit-term' or isinstance(exc, GitHubReadError) else {}
        print(json.dumps(dict(status='HELD', stage='finite_host_admission_or_preparation',
                              exception_type=type(exc).__name__, **detail)))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
