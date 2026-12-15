import test, {afterEach} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {execFileSync, spawnSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import handler, {prove} from './proof.mjs';
import {feeds, repo, repoId} from './registry.mjs';

const file = 'qa-external-trigger.yml';
const path = '.github/workflows/' + file;
const start = Date.UTC(2026, 11, 15);
const event = {scheduledTime: start, cron: '0 0 15 12 *'};
const sha = 'a'.repeat(40);
const leaves = [[path, '100644', sha]];
const source = createHash('sha256').update(JSON.stringify(leaves)).digest('hex');
const proof = start + '/' + 'a'.repeat(32) + '/' + source;
const pair = await crypto.subtle.generateKey({
  name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256', modulusLength: 2048,
  publicExponent: new Uint8Array([1,0,1])
}, true, ['sign','verify']);
const key = Buffer.from(await crypto.subtle.exportKey('pkcs8', pair.privateKey)).toString('base64');
const env = {PROOF: {actor:'42', window:proof}, APP_ID:'5', INSTALLATION_ID:'6',
  APP_KEY:'-----BEGIN PRIVATE KEY-----\n' + key + '\n-----END PRIVATE KEY-----'};
const clock = Date.now;
const log = console.log;
const fetch = globalThis.fetch;
afterEach(() => { Date.now = clock; console.log = log; globalThis.fetch = fetch; });

function fixture(options = {}) {
  const calls = [];
  Date.now = () => start + 100;
  const api = '/repos/' + repo + '/actions/';
  const workflow = api + 'workflows/' + file;
  globalThis.fetch = async (url, req) => {
    const dst = new URL(url);
    calls.push(dst.pathname);
    assert.equal(dst.origin, 'https://api.github.com');
    assert.equal(req.redirect, 'manual');
    if (dst.pathname === '/app/installations/6/access_tokens') {
      assert.deepEqual(JSON.parse(req.body), {repository_ids:[repoId], permissions:{actions:'write'}});
      return Response.json({token:'private-fixture', expires_at:new Date(start+3600000).toISOString(),
        permissions:{actions:'write',metadata:'read'}}, {status:201});
    }
    if (dst.pathname === workflow + '/runs') {
      if (options.slow) Date.now = () => start + 60000;
      return Response.json(options.inventory || {total_count:0,workflow_runs:[]});
    }
    if (dst.pathname === workflow + '/dispatches') {
      assert.equal(req.method,'POST');
      assert.deepEqual(JSON.parse(req.body),{ref:'main',inputs:{proof}});
      if (options.lost) throw Error('private-fixture');
      return Response.json({workflow_run_id:123});
    }
    assert.equal(dst.pathname, api + 'runs/123');
    return Response.json({id:123, path, event:'workflow_dispatch', run_number:1, run_attempt:1,
      head_sha:sha, head_branch:'main', actor:{type:'Bot',id:42},
      repository:{id:repoId},head_repository:{id:repoId},...options.row});
  };
  return calls;
}

test('scheduled entry keeps the raw event and invocation clocks inside the same UTC minute', async () => {
  for (const [offset, arrival] of [[0, 100], [48000, 48783], [48774, 48783], [59999, 59999]]) {
    const calls = fixture();
    Date.now = () => start + arrival;
    let result, disabled = false;
    console.log = line => { result = JSON.parse(line); };
    await handler.scheduled({...event, scheduledTime:start + offset, noRetry(){ disabled = true; }}, env);
    assert.equal(disabled, true);
    assert.equal(result.status, 'created');
    assert.equal(result.scheduled, start + offset);
    assert.equal(result.invoked, start + arrival);
    assert.equal(result.sent, start + arrival);
    assert.deepEqual(calls.filter(p => p.endsWith('/dispatches')),
      ['/repos/' + repo + '/actions/workflows/' + file + '/dispatches']);
  }
});

test('invalid and out-of-minute timestamps never reach authentication', async () => {
  const calls = fixture();
  for (const scheduledTime of [undefined, null, String(start), NaN, Infinity, -Infinity,
    start + 0.5, start - 1, start + 60000, Date.UTC(2027, 11, 15)]) {
    assert.equal((await prove({...event, scheduledTime}, env)).status, 'inactive');
  }
  assert.equal((await prove({cron:event.cron}, env)).status, 'inactive');
  assert.equal(calls.length, 0);
});

test('a sub-minute event cannot shift the entry or pre-POST deadline', async () => {
  const late = {...event, scheduledTime:start + 48000};
  const calls = fixture({slow:true});
  Date.now = () => start + 60000;
  assert.equal((await prove(late, env)).status, 'inactive');
  assert.equal(calls.length, 0);
  Date.now = () => start + 48783;
  assert.equal((await prove(late, env)).status, 'expired');
  assert.equal(calls.length, 2);
  assert.ok(!calls.some(p => p.endsWith('/dispatches')));
});

test('inactive, wrong occurrence, wrong target and expired never mint', async () => {
  const calls = fixture();
  for (const config of [undefined, {}, {enabled:false}, {...env.PROOF,workflow:'other'},
    {...env.PROOF,window:proof.toUpperCase()}, {...env.PROOF,actor:''}])
    assert.equal((await prove(event,{...env,PROOF:config})).status,'inactive');
  for (const e of [{...event,cron:'* * * * *'},{...event,scheduledTime:start+60000}])
    assert.equal((await prove(e,env)).status,'inactive');
  for (const diff of [-1,60000,365*86400000]) {
    Date.now = () => start + diff;
    assert.equal((await prove(event,env)).status,'inactive');
  }
  assert.equal(calls.length,0);
});

test('scheduled only, one fixed diagnostic POST and bounded readback', async () => {
  const calls = fixture();
  assert.deepEqual(Object.keys(handler),['scheduled']);
  assert.ok(!Object.values(feeds).some(f => f.workflow === file));
  const result = await prove(event,env);
  assert.equal(result.status,'created');
  assert.equal(result.id,123);
  assert.equal(calls.length,4);
  assert.equal(calls.filter(p => p.endsWith('/dispatches')).length,1);
  for (const k of ['invoked','sent','received']) assert.equal(result[k],start+100);
});

test('visible replay, incomplete inventory and deadline during reads stop before dispatch',async () => {
  for (const options of [{inventory:{total_count:1,workflow_runs:[{}]}},{inventory:{}},{slow:true}]) {
    const calls = fixture(options);
    assert.ok(['nonempty-inventory','expired'].includes((await prove(event,env)).status));
    assert.equal(calls.length,2);
  }
});

test('wrong readback identity cannot confirm a POST',async () => {
  for (const row of [{actor:{id:8,type:'Bot'}},{head_branch:'other'},{path:'other'},{run_attempt:2},
    {event:'schedule'},{repository:{id:1}},{run_number:2},{head_sha:'missing'}]) {
    const calls = fixture({row});
    assert.equal((await prove(event,env)).status,'ambiguous');
    assert.equal(calls.length,4);
  }
});

test('lost result logs only safe stage and times, no retry',async () => {
  const calls = fixture({lost:true});
  let output, disabled = false;
  console.log = line => { output = JSON.parse(line); };
  await handler.scheduled({...event,noRetry(){disabled=true;}},env);
  assert.equal(disabled,true);
  assert.deepEqual(output,{invoked:start+100,scheduled:start,status:'ambiguous',sent:start+100,ended:start+100});
  assert.equal(calls.length,3);
});

test('execute the actual inline check with denied network and fixed Git objects', () => {
  const yml = JSON.parse(execFileSync('ruby',['-ryaml','-rjson','-e',
    'puts JSON.generate(YAML.load(STDIN.read))'],{input:readFileSync(path)}));
  assert.deepEqual(Object.keys(yml.on || yml.true),['workflow_dispatch']);
  assert.deepEqual(Object.keys(yml.jobs),['verify']);
  const job = yml.jobs.verify;
  assert.deepEqual(yml.permissions,{});
  assert.deepEqual(job.permissions,{contents:'read'});
  assert.equal(job['timeout-minutes'],5);
  assert.equal(job.steps.length,1);
  const body = job.steps[0].run.split("\n").slice(1,-2).join("\n");
  const prep = `
import io, os, subprocess, time, json, sys
data = json.load(sys.stdin)
time.time = lambda: data["now"]
def fake(cmd, timeout):
    assert cmd[:2] == ["gh","api"] and cmd[2].startswith("repos/${repo}/git/")
    return json.dumps(data["tree"] if "trees/" in cmd[2] else data["commit"])
subprocess.check_output = fake
open = lambda name: io.StringIO(json.dumps(data["event"]))
`;
  const context = {GITHUB_REPOSITORY:repo,GITHUB_REPOSITORY_ID:String(repoId),GITHUB_RUN_ID:'123',
    GITHUB_WORKFLOW_REF:repo+'/'+path+'@refs/heads/main',GITHUB_WORKFLOW_SHA:sha,GITHUB_SHA:sha,
    GITHUB_EVENT_NAME:'workflow_dispatch',GITHUB_REF:'refs/heads/main',GITHUB_RUN_NUMBER:'1',
    GITHUB_RUN_ATTEMPT:'1',EXPECTED_ACTOR:'42',EXPECTED_WINDOW:proof,GITHUB_ACTOR_ID:'42',GITHUB_EVENT_PATH:'fixture'};
  const input = {now:start/1000+1,event:{sender:{id:42,type:'Bot'},inputs:{proof}},
    commit:{sha,tree:{sha}},tree:{sha,truncated:false,tree:[
      {path,type:'blob',mode:'100644',sha},{path:'docs/data/live.csv',type:'blob',mode:'100644',sha}]}};
  function check(env={},delta={}) {
    return spawnSync('python3',['-I','-B','-c',prep+body],{env:{PATH:process.env.PATH,...context,...env},
      input:JSON.stringify({...input,...delta}),encoding:'utf8'});
  }
  const ok = check();
  assert.equal(ok.status,0,ok.stderr);
  assert.equal(JSON.parse(ok.stdout).source,sha);
  for (const change of [{GITHUB_ACTOR_ID:'43'},{GITHUB_REF:'refs/heads/alt'},{GITHUB_WORKFLOW_SHA:'b'.repeat(40)},
    {GITHUB_RUN_ATTEMPT:'2'},{EXPECTED_WINDOW:proof.replace('a','b')}])
    assert.equal(check(change).status,1);
  for (const change of [{now:start/1000+480},{tree:{...input.tree,truncated:true}},
    {tree:{...input.tree,tree:[{path,type:'blob',mode:'100644',sha:'c'.repeat(40)}]}}])
    assert.equal(check({},change).status,1);
});
