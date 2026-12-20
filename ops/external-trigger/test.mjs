import {test, beforeEach, afterEach} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {due, opportunity, feeds, repo, repoId, watchdog} from './registry.mjs';
import {jwt, installation, history, dispatch} from './github.mjs';
import {decide} from './receive.mjs';

const originalClock = Date.now;
const now = Date.parse('2026-12-13T13:41:00Z');
const route = feeds.groundwater;
const config = (enroll, mode = 'cloudflare_primary', overrides = {}) => ({enroll, default: mode, overrides, actor:99});
const records = [];
const result = body => Response.json(body);
let respond;
globalThis.fetch = async (url, options) => {
  assert.equal(new URL(url).origin, 'https://api.github.com');
  assert.equal(options.redirect, 'manual');
  assert.equal(options.headers['X-GitHub-Api-Version'], '2026-03-10');
  assert.ok(options.signal instanceof AbortSignal);
  records.push([options.method, new URL(url).pathname]);
  if (!respond) throw Error('network denied');
  return respond(url, options);
};
const {default: worker, tick} = await import('./worker.mjs');
assert.equal(records.length, 0);
beforeEach(() => { records.length = 0; respond = null; Date.now = () => now; });
afterEach(() => { Date.now = originalClock; });

const pair = await crypto.subtle.generateKey({
  name:'RSASSA-PKCS1-v1_5', hash:'SHA-256', modulusLength:2048, publicExponent:new Uint8Array([1,0,1])
}, true, ['sign','verify']);
const der = await crypto.subtle.exportKey('pkcs8', pair.privateKey);
const env = {
  APP_ID:'123', INSTALLATION_ID:'654', TRIGGERS:config(['groundwater']),
  APP_KEY:'-----BEGIN PRIVATE KEY-----\n' + Buffer.from(der).toString('base64') + '\n-----END PRIVATE KEY-----',
};
function row(n, age = 0, bot = true, feed = route) {
  return {id: 1000+n, run_number:n, workflow_id:1234, run_attempt:1,
    head_sha:'a'.repeat(40), path:'.github/workflows/'+feed.workflow,
    event:bot ? 'workflow_dispatch' : 'schedule', head_branch:'main',
    actor:bot ? {id:99,type:'Bot'} : {id:88,type:'User'},
    repository:{id:repoId},head_repository:{id:repoId},
    status:'in_progress', created_at:new Date(now-age*60000).toISOString()};
}
const past = {...row(1, 1440), status:'completed', conclusion:'success'};
const list = rows => result({total_count: rows.length,workflow_runs:rows});
function context(r) {
  return {GITHUB_ACTOR:r.actor.type === 'Bot' ? 'test[bot]' : 'human',
    GITHUB_ACTOR_ID:String(r.actor.id), GITHUB_RUN_ID:String(r.id), GITHUB_RUN_NUMBER:String(r.run_number),
    GITHUB_RUN_ATTEMPT:String(r.run_attempt), GITHUB_EVENT_NAME:r.event, GITHUB_SHA:r.head_sha, GITHUB_REF:'refs/heads/main',
    BRIM_TRIGGER_ACTOR_ID:'99', GITHUB_REPOSITORY:repo, GITHUB_REPOSITORY_ID:String(repoId),
    GITHUB_WORKFLOW_REF:repo+'/'+r.path+'@refs/heads/main',GH_TOKEN:'fixture'};
}
function simulate(rows, post, jobs) {
  respond = (url, options) => {
    if (url.endsWith('/access_tokens')) {
      assert.deepEqual(JSON.parse(options.body), {repository_ids:[repoId], permissions:{actions:'write'}});
      return Response.json({token:'only-a-fixture',permissions:{actions:'write', metadata:'read'},
        expires_at:new Date(Date.now()+3600000).toISOString()}, {status:201});
    }
    if (url.endsWith('/dispatches')) return post(options);
    if (url.includes('/runs?')) return list(rows);
    if (url.includes('/jobs?')) return result(jobs);
    return result(rows.find(r => url.endsWith('/runs/'+r.id)));
  };
}

function readWorkflows(paths) {
  const base = new URL('../../.github/workflows/',import.meta.url);
  return JSON.parse(execFileSync('ruby',['-ryaml','-rjson','-e',
    'puts JSON.generate(ARGV.map { |f| YAML.load_file(f) })',...paths],{cwd:base}));
}

// Use the actual YAML as an independent description of every preparation step.
// GitHub adds setup and cleanup, with a gap before post-action step numbers.
function noWorkJobs(app, workflow) {
  const plan = workflow.jobs['prepare-candidate'].steps;
  assert.equal(plan[1].run, 'node ops/external-trigger/receive.mjs');
  assert.ok(plan.slice(2).every(step => step.if));
  const labels = ['Set up job', ...plan.map(s => s.name), 'Post ' + plan[0].name, 'Complete job'];
  const steps = labels.map((name,i) => ({
    name, status:'completed', number:i <= plan.length ? i+1 : i+plan.length+2,
    conclusion:i === 2 ? app.conclusion : i >= 3 && i <= plan.length ? 'skipped' : 'success',
  }));
  const common = {run_id:app.id,run_attempt:1,head_sha:app.head_sha,head_branch:'main',status:'completed'};
  return {total_count:2,jobs:[
    {...common,id:5101,name:'prepare-candidate',conclusion:app.conclusion,steps},
    {...common,id:5102,name:'publish-to-main',conclusion:'skipped',steps:[]},
  ]};
}

test('no HTTP route, inert defaults, held entries and bad targets never mint', async () => {
  assert.deepEqual(Object.keys(worker), ['scheduled']);
  const wrangler = JSON.parse(readFileSync(new URL('wrangler.json', import.meta.url)));
  assert.deepEqual(wrangler.triggers.crons, []);
  assert.equal(wrangler.workers_dev || wrangler.preview_urls, false);
  for (const value of [undefined, wrangler.vars.TRIGGERS, config(['groundwater'],'off'),
    config(['groundwater'], 'cloudflare_primary', {groundwater:'off'}), config(['dendra']),
    config(['__proto__']),config(['groundwater'],'bad')]) {
    await tick(now,{...env,TRIGGERS:value},()=>{});
  }
  const t = Date.parse('2026-12-13T12:29:00Z');
  Date.now = () => t;
  await tick(t,{...env, TRIGGERS:config(['reservoirs'],'off')},()=>{});
  await tick(t-60000,env);
  await assert.rejects(dispatch({workflow:'../cdec-live-control.yml'},'fixture'));
  assert.deepEqual(records, []);
});

test('all 16 reviewed producers, typed publication inputs, actual lock and publisher contracts', () => {
  const paths = [...new Set([...Object.values(feeds).map(f => f.producer || f.workflow),watchdog])];
  assert.equal(paths.length,17);
  const docs = readWorkflows(paths);
  for (const [name,feed] of Object.entries(feeds)) {
    const doc = docs[paths.indexOf(feed.producer || feed.workflow)];
    const trigger = doc.on || doc.true;
    assert.ok(trigger.schedule.length && Object.hasOwn(trigger,'workflow_dispatch'), name);
    assert.equal(doc.jobs['prepare-candidate'].permissions.contents,'read');
    const publisher = doc.jobs['publish-to-main'];
    assert.deepEqual(publisher.concurrency, {group:'brim-live-main-publish','cancel-in-progress':false,queue:'max'});
    assert.match(publisher.if,/refs\/heads\/main/);
    if (['scan','snotel','swe'].includes(name)) {
      assert.deepEqual(doc.jobs['prepare-candidate'].concurrency,
        {group:'nrcs-provider-preparation','cancel-in-progress':false,queue:'max'});
    } else if (feed === feeds.reservoirs) {
      // Reservoirs retains its native workflow until the CDEC source transition.
      assert.equal(feed.workflow,'build-cdec-reservoir-feed.yml');
      const file = new URL('../../.github/workflows/' + feed.workflow,import.meta.url);
      assert.equal(createHash('sha256').update(readFileSync(file)).digest('hex'),
        '2fbabdc3b57e81ff59d170cb17a1890317eb1599d6a5906587b7c9b1e64dfffa');
      const prep = doc.jobs['prepare-candidate'];
      assert.deepEqual(trigger.schedule,[{cron:'29 */3 * * *'}]);
      assert.deepEqual(prep.permissions,{contents:'read',actions:'read'});
      assert.equal(prep.steps.some(step => step.id === 'trigger'),false);
      assert.equal(prep.steps.find(step => step.id === 'cdec_build').uses,'./.github/actions/cdec-controlled-build');
    } else if (!feed.producer) {
      const prep = doc.jobs['prepare-candidate'];
      assert.equal(prep.permissions.actions,'read');
      assert.equal(prep.steps[1].id,'trigger');
      assert.match(prep.steps[2].if,/trigger.outputs.proceed/);
    }
    for (const [key,value] of Object.entries(feed.inputs)) {
      assert.equal(trigger.workflow_dispatch.inputs[key].type, typeof value);
    }
    if (['cnrfc','cbrfc','winter'].includes(name)) assert.equal(feed.inputs.publish,true);
    if (!feed.producer) {
      assert.equal(trigger.schedule[0].timezone || 'UTC',feed.zone);
      for (const time of feed.times) {
        assert.ok(trigger.schedule.some(s => {
          const [m,h] = s.cron.split(' ');
          return m.split(',').includes(String(time%60)) &&
            (h.startsWith('*/') ? Math.floor(time/60)%Number(h.slice(2)) === 0 : h.split(',').includes(String(Math.floor(time/60))));
        }), name);
      }
    }
  }
  const delta = docs[paths.indexOf(feeds.delta.workflow)].jobs['prepare-candidate'].steps;
  const check = delta.find(s => s.id === 'delta_ops_precheck');
  assert.match(check.env.AUTOMATIC_DISPATCH,/steps.trigger.outputs.automatic/);
  assert.match(check.run,/AUTOMATIC_DISPATCH:-false/);
  assert.deepEqual(feeds.delta.inputs,{gmail_canary:false,canary_source_sha:''});
  assert.equal(feeds.qpf.inputs.cycle_utc,'');
  const scan = docs[paths.indexOf(feeds.scan.workflow)].jobs['prepare-candidate'];
  assert.equal(scan.steps[0]['timeout-minutes'],8);
  assert.equal(scan.steps[0].with['fetch-depth'],0);
  assert.equal(scan.steps.filter(s => s.if?.includes('always()') && s.if.includes("source_checkout.outcome == 'success'")).length,2);
});

test('overrides, native head start, retired SWE crons and no replay', () => {
  const cfg = config(['groundwater'],'off',{groundwater:'github_primary'});
  assert.equal(due(cfg,now).length,0);
  assert.equal(due(cfg,now+7*60000).length,1);
  assert.equal(due(cfg,now+8*60000).length,0);
  assert.equal(due(env.TRIGGERS,now).length,1);
  assert.equal(due(config(['swe']),Date.parse('2026-12-13T19:47:00Z')).length,0);
  assert.equal(due(config(['swe']),Date.parse('2026-12-13T22:20:00Z')).length,0);
});

test('only the genuine scheduled minute can carry into the next slot', async () => {
  const t = Date.parse('2026-12-13T13:37Z');
  const active = {...env,TRIGGERS:config(['snotel'])};
  const end = Date.parse('2026-12-13T18:11Z');
  assert.equal(due(active.TRIGGERS,t)[0].until,end);
  assert.equal(due(config(['snotel'],'github_primary'),t+420000)[0].until,end+420000);
  assert.throws(()=>due({...active.TRIGGERS,actor:undefined},t));
  Date.now = () => t + 5;
  for (const bad of [undefined,null,NaN,t+6,t+0.1,String(t),t-60000]) await tick(bad,active);
  Date.now = () => end;
  await tick(t,active);
  await tick(end-60000,active);
  assert.deepEqual(records,[]);
  let noRetry = 0;
  await worker.scheduled({scheduledTime:end-60000,noRetry(){ noRetry++; }},active);
  assert.equal(noRetry,1);
  await worker.scheduled({scheduledTime:end-60000},active);
  assert.deepEqual(records,[]);
});

test('clock crossing during history, late delivery, actor and final expiry', async () => {
  for (const [name,stamp,entry,send,expected] of [
    ['snotel','13:37',59549,61000,'created-1002'],
    ['scan','19:43',14*3600000,14*3600000+100,'created-1002'],
    ['swe','15:07',12*3600000,12*3600000+100,'created-1002'],
    ['scan','14:30',1000,2000,'accepted-unconfirmed'],
    ['snotel','13:37',1000,274*60000,'expired-tick'],
  ]) {
    const t = Date.parse('2026-12-13T'+stamp+'Z');
    let clock = t+entry;
    Date.now = () => clock;
    const rows = [{...row(1,1440,true,feeds[name]),status:'completed'}];
    let posts = 0;
    simulate(rows, options => {
      assert.deepEqual(JSON.parse(options.body), {ref:'main', inputs:due(config([name]),t)[0].inputs});
      posts++;
      const created = row(2,0,true,feeds[name]);
      if (expected === 'accepted-unconfirmed') created.actor.id++;
      rows.unshift(created);
      return result({workflow_run_id:1002});
    });
    const base = respond;
    respond = (url,options) => {
      if (url.includes('/runs?')) clock = t+send;
      return base(url,options);
    };
    const log = [];
    await tick(t+5,{...env,TRIGGERS:config([name])},(...args)=>log.push(args));
    assert.equal(log[0][3],expected);
    assert.equal(log[0][2].scheduled,t+5);
    assert.equal(log[0][2].invoked,t+entry);
    assert.equal(posts,expected === 'expired-tick' ? 0 : 1);
    assert.equal(log[0][2].request,posts ? t+send : undefined);
  }
});

test('one watchdog, no direct wind targets, opt-out preserved', async () => {
  const t = Date.parse('2026-12-13T13:50:00Z');
  const names = ['asos','hrrr','nbm','gfs'];
  const routes = due(config(names,'cloudflare_primary',{gfs:'off'}),t);
  assert.equal(routes.length,1);
  assert.equal(routes[0].workflow,watchdog);
  assert.equal(routes[0].inputs.wind_subset,'asos,hrrr,nbm');
  const mixed = config(names,'cloudflare_primary',{nbm:'github_primary'});
  assert.equal(due(mixed,t)[0].inputs.wind_subset,'asos,gfs,hrrr');
  assert.equal(due(mixed,t+420000)[0].inputs.wind_subset,'nbm');
  const current = row(1,-9,true,feeds.asos);
  simulate([current]);
  const ok = await decide(context(current),routes[0].inputs,t);
  assert.equal(ok.subset.split(',').length,3);
  await assert.rejects(decide(context(current),{wind_subset:'dendra'},t));
  const native = row(2,-10,false,feeds.gfs);
  const steps = ['Check production opportunity','Selected wind targets '+ok.subset,
    'Check coverage and dispatch repairs'].map((name,number)=>({name,number,conclusion:'success'}));
  const jobs = {total_count:1,jobs:[{name:'check-feeds',status:'completed',run_attempt:1,
    run_id:current.id,head_sha:current.head_sha,steps}]};
  simulate([native,{...current,status:'completed'}],null,jobs);
  assert.equal((await decide(context(native),{},t+60000)).subset,feeds.gfs.producer);
  steps.splice(1,1);
  await assert.rejects(decide(context(native),{},t+60000));
});

test('Pacific local clocks including DST and year crossing, UTC forecast opportunities', () => {
  for (const iso of ['2026-11-01T17:30Z','2027-03-14T16:30Z','2026-10-01T16:30Z']) {
    const t = Date.parse(iso);
    assert.equal(due(config(['delta']),t)[0].slot,t);
    assert.equal(opportunity(feeds.delta,t+60000),t);
  }
  assert.equal(opportunity(feeds.cbrfc, Date.parse('2026-11-01T16:13Z')), Date.parse('2026-10-31T15:14Z'));
  for (const stamp of ['2026-09-30T20:18Z','2026-09-30T21:10Z','2026-10-01T02:18Z']) {
    assert.equal(due(config(['qpf']),Date.parse(stamp)).length,1);
  }
});

test('installation requests never follow a redirect or issue a second request', async () => {
  for (const status of [301,302,303,307,308]) {
    records.length = 0;
    respond = () => new Response(null, {status, headers:{Location:'https://redirect.invalid/never'}});
    await assert.rejects(installation(env, now), /unexpected response/);
    assert.deepEqual(records, [['POST','/app/installations/654/access_tokens']]);
  }
});

test('fresh signed JWT, pinned single-repository installation, accepted vs created', async () => {
  const [h,c,s] = (await jwt(env,now)).split('.');
  const claims = JSON.parse(Buffer.from(c,'base64url'));
  assert.equal(claims.exp-claims.iat,360);
  assert.ok(await crypto.subtle.verify('RSASSA-PKCS1-v1_5',pair.publicKey,
    Buffer.from(s,'base64url'),Buffer.from(h+'.'+c)));
  const rows = [past];
  simulate(rows,options => {
    assert.deepEqual(JSON.parse(options.body),{ref:'main',inputs:{}});
    rows.unshift(row(2));
    return result({workflow_run_id:1002});
  });
  const log = [];
  await tick(now,env,(...args)=>log.push(args.at(-1)));
  await tick(now,env,(...args)=>log.push(args.at(-1)));
  assert.deepEqual(log,['created-1002','existing-run']);
  assert.equal(records.filter(r => r[1].endsWith('/dispatches')).length,1);
});

test('ambiguous POST gets one observation and no automatic repeat, no raw diagnostics', async () => {
  for (const post of [()=>new Response(null,{status:204}),()=>result({}),()=>{throw Error('sensitive fixture');}]) {
    records.length = 0;
    simulate([past],post);
    const events=[];
    await tick(now,env,(...args)=>events.push(args.at(-1)));
    assert.deepEqual(events,['ambiguous-defer']);
    assert.equal(records.filter(r => r[1].endsWith('/dispatches')).length,1);
    assert.equal(records.filter(r => r[0] === 'GET').length,2);
  }
});

test('receiver elects lowest visible run across concurrent starts, restarts and later native starts', async () => {
  for (const firstBot of [true,false]) {
    const first = row(2,0,firstBot);
    const second = row(3,0,!firstBot);
    const third = row(4);
    simulate([third,second,first,past],null,{total_count:1,jobs:[{
      run_id:first.id,head_sha:first.head_sha,run_attempt:1,name:'prepare-candidate',
      conclusion:'failure',steps:[{name:'Build',conclusion:'failure'}],
    }]});
    assert.equal((await decide(context(first),{})).proceed,true);
    assert.equal((await decide(context(second),{})).proceed,false);
    first.status = 'completed';
    for (const outcome of ['success','failure','cancelled']) {
      first.conclusion = outcome;
      assert.equal((await decide(context(second),{})).proceed,false);
      assert.equal((await decide(context(third),{})).proceed,false);
    }
  }
  const current = row(3);
  simulate([current,past]);
  await assert.rejects(decide(context(current),{}));
  simulate([past]);
  await assert.rejects(decide(context(current),{}));
});

test('incomplete pages, wrong identity, stale App starts and changed arguments fail closed', async () => {
  const current = row(2);
  simulate([current,past]);
  for (const change of [{BRIM_TRIGGER_ACTOR_ID:'88'}, {GITHUB_RUN_ATTEMPT:'2'}, {GITHUB_REF:'refs/heads/dev'},
                        {GITHUB_SHA:'b'.repeat(40)}, {GITHUB_REPOSITORY:'other/repo'}]) {
    await assert.rejects(decide({...context(current),...change},{}));
  }
  const bad = row(2,0,true,feeds.delta);
  simulate([bad,past]);
  await assert.rejects(decide(context(bad),{gmail_canary:'true',canary_source_sha:''}),/production inputs/);
  respond = () => result({total_count:2,workflow_runs:[past]});
  await assert.rejects(history(route.workflow,'fixture',now));
  respond = () => new Response('x'.repeat(1048577));
  await assert.rejects(history(route.workflow,'fixture',now),/oversized/);
  respond = () => result({total_count:1,workflow_runs:[{...past,path:'wrong'}]});
  await assert.rejects(history(route.workflow,'fixture',now));
  const stale = row(1,-11);
  simulate([stale]);
  assert.equal((await decide(context(stale),{},now+660000)).proceed,false);
});

test('ordinary manual, native without enrollment, incomplete active history and mode switch', async () => {
  const native = row(2,0,false);
  const manual = {...native,event:'workflow_dispatch'};
  assert.equal((await decide(context(manual),{})).automatic,false);
  assert.equal((await decide({...context(native),BRIM_TRIGGER_ACTOR_ID:''},{})).proceed,true);
  assert.equal(records.length,0);
  simulate([native,past]);
  const logs = [];
  Date.now = () => now+7*60000;
  await tick(Date.now(),{...env,TRIGGERS:config(['groundwater'],'github_primary')},(...args)=>logs.push(args.at(-1)));
  assert.deepEqual(logs,['existing-run']);
  assert.equal(records.filter(r => r[1].endsWith('/dispatches')).length,0);
});

test('late App does no work, then native fallback inspects the complete producer graph', async () => {
  const routes = Object.values(feeds).filter(f => !f.producer &&
    ![feeds.scan,feeds.snotel,feeds.swe,feeds.reservoirs].includes(f));
  const docs = readWorkflows(routes.map(f => f.workflow));
  assert.equal(routes.length,8);
  for (const [i,feed] of routes.entries()) {
    const slot = opportunity(feed,now);
    const start = mins => new Date(slot+mins*60000).toISOString();
    const app = {...row(1,0,true,feed),created_at:start(11)};
    simulate([app]);
    const inputs = Object.fromEntries(Object.entries(feed.inputs).map(([k,v])=>[k,String(v)]));
    assert.equal((await decide(context(app),inputs,slot+14*60000)).proceed,false);
    app.status = 'completed';
    app.conclusion = 'success';
    const native = {...row(2,0,false,feed),created_at:start(19),head_sha:'b'.repeat(40)};
    const jobs = noWorkJobs(app,docs[i]);
    simulate([native,app],null,jobs);
    assert.equal((await decide(context(native),{},slot+22*60000)).proceed,true,feed.workflow);
    assert.ok(records.at(-1)[1].endsWith('/runs/'+app.id+'/attempts/1/jobs'));
  }
});

test('a checked but unchanged cycle, attempted work and incomplete steps cannot reopen the slot', async () => {
  const [qpf,gw] = readWorkflows([feeds.qpf.workflow,route.workflow]);
  const app = {...row(1,0,true,feeds.qpf),status:'completed',conclusion:'success'};
  const native = row(2,0,false,feeds.qpf);
  const checked = noWorkJobs(app,qpf);
  // Complete cycle discovery and comparison, with build, upload and publish skipped.
  const steps = checked.jobs[0].steps;
  const compare = steps.findIndex(s=>s.name === 'Compare preflight cycle with branch-tip canonical state');
  assert.ok(compare > 3);
  for (const s of steps.slice(3,compare+1)) s.conclusion = 'success';
  simulate([native,app],null,checked);
  assert.equal((await decide(context(native),{})).proceed,false);

  const prior = {...row(1),status:'completed',conclusion:'success'};
  const later = row(2,0,false);
  for (const change of [
    ([p])=>p.steps.splice(4,1), ([p])=>p.steps[5].number++, ([p])=>p.steps[4].name='unverified',
    ([p])=>p.steps[3].status='in_progress', ([p])=>p.status='in_progress',
    ([p])=>p.steps[2].conclusion='skipped', ([p])=>p.steps.at(-2).conclusion='failure',
    ([p])=>p.head_branch='dev', ([p,u])=>u.id=p.id,
    ([,u])=>u.steps.push({}), ([,u])=>u.conclusion='success', jobs=>jobs.pop(),
  ]) {
    const inventory = noWorkJobs(prior,gw);
    change(inventory.jobs);
    inventory.total_count = inventory.jobs.length;
    simulate([later,prior],null,inventory);
    assert.equal((await decide(context(later),{})).proceed,false);
  }
  // A successful production acquisition still counts even when no newer
  // measurements were found. A skipped publisher cannot erase that work.
  const collected = noWorkJobs(prior,gw);
  for (const s of collected.jobs[0].steps) s.conclusion='success';
  simulate([later,prior],null,collected);
  assert.equal((await decide(context(later),{})).proceed,false);
  collected.jobs[1].conclusion='success';
  collected.jobs[1].steps=gw.jobs['publish-to-main'].steps.map((s,i)=>({
    name:s.name,number:i+2,status:'completed',conclusion:'success'}));
  assert.equal((await decide(context(later),{})).proceed,false);

  prior.conclusion = 'failure';
  const gateFailure = noWorkJobs(prior,gw);
  simulate([later,prior],null,gateFailure);
  assert.equal((await decide(context(later),{})).proceed,true);
  const attempt = gateFailure.jobs[0].steps;
  const build = attempt.findIndex(s=>s.name === 'Build isolated USGS groundwater candidate');
  assert.ok(build > 3);
  for (const s of attempt.slice(2,build)) s.conclusion='success';
  attempt[build].conclusion='failure';
  assert.equal((await decide(context(later),{})).proceed,false);
});

test('unbound job, source or App evidence never proves a provider-free completion', async () => {
  const [gw] = readWorkflows([route.workflow]);
  const app = {...row(1),status:'completed',conclusion:'success'};
  const native = row(2,0,false);
  const jobs = noWorkJobs(app,gw);
  for (const edit of [{head_sha:'c'.repeat(40)},{run_attempt:2},{actor:{id:99,type:'User'}},
                      {actor:{id:77,type:'Bot'}},{workflow_id:88},{head_repository:{id:76}}]) {
    simulate([native,{...app,...edit}],null,jobs);
    await assert.rejects(decide(context(native),{}));
  }
  for (const edit of [{run_id:999},{head_sha:undefined},{run_attempt:2}]) {
    const unbound = structuredClone(jobs);
    Object.assign(unbound.jobs[0],edit);
    simulate([native,app],null,unbound);
    await assert.rejects(decide(context(native),{}),/unbound/);
  }
  simulate([native,app],null,{...jobs,total_count:3});
  await assert.rejects(decide(context(native),{}),/unbound/);
  simulate([native,{...app,status:'in_progress'}],null,jobs);
  assert.equal((await decide(context(native),{})).proceed,false);
});

test('native reruns retain overlap checks and human modes, App replay and CDEC retry stay closed', async () => {
  const native = {...row(1,0,false),run_attempt:2};
  simulate([native]);
  for (const binding of ['','99']) {
    assert.equal((await decide({...context(native),BRIM_TRIGGER_ACTOR_ID:binding},{})).proceed,true);
  }
  const human = {...native,event:'workflow_dispatch'};
  assert.deepEqual(await decide(context(human),{}),{proceed:true,automatic:false});
  await assert.rejects(decide({...context(native),GITHUB_RUN_ATTEMPT:'3'},{}),/run identity/);
  respond = url => url.includes('/runs?') ? list([{...native,run_attempt:1}]) : result(native);
  await assert.rejects(decide(context(native),{}),/snapshot/);
  for (const r of [row(1),row(1,0,false,feeds.reservoirs)]) {
    r.run_attempt=2;
    simulate([r]);
    await assert.rejects(decide(context(r),{}),/unexpected source/);
  }
  const second = {...row(2,0,false),run_attempt:2};
  simulate([second,row(1)]);
  assert.equal((await decide(context(second),{})).proceed,false);
});

test('production manual takes precedence over automation, positive forecast dry run does not', async () => {
  const feed = feeds.winter;
  const app = row(2,0,true,feed);
  const human = {...row(1,0,false,feed),event:'workflow_dispatch',status:'completed',conclusion:'success'};
  const step = {name:'Check production opportunity',conclusion:'skipped'};
  const job = {run_attempt:1,run_id:human.id,head_sha:human.head_sha,steps:[step],
    name:'prepare-candidate',conclusion:'success'};
  const t = Date.parse('2026-12-13T14:08:00Z');
  human.created_at = app.created_at = new Date(t).toISOString();
  simulate([app,human],null,{total_count:1,jobs:[job]});
  assert.equal((await decide(context(app),{publish:'true'},t)).proceed,true);
  step.conclusion = 'success';
  assert.equal((await decide(context(app),{publish:'true'},t)).proceed,false);
  await assert.rejects(dispatch({...feed,inputs:{publish:false}},'fixture'));
  await assert.rejects(dispatch({...feeds.delta,inputs:{gmail_canary:true}},'fixture'));
});

test('inconsistent page boundaries never complete the prefix', async () => {
  const rows = Array.from({length:31},(_,i)=>row(31-i));
  respond = url => result({total_count:31,workflow_runs:url.endsWith('page=1') ? rows.slice(0,30) : rows.slice(30)});
  assert.equal((await history(route.workflow,'fixture',now)).length,31);
  rows[30] = rows[29];
  await assert.rejects(history(route.workflow,'fixture',now));
});

test('one failed route cannot block a concurrent independent tick decision', async () => {
  // With the former 22:20 coincidence gone, exercise a genuine overlap:
  // 09:30 PDT Delta and the 16:23 UTC streamflow backup.
  const t = Date.parse('2027-06-13T16:30Z');
  Date.now = () => t;
  const events = [];
  const old = {...row(1,0,true,feeds.delta),status:'completed',created_at:new Date(t-86400000).toISOString()};
  simulate([old],()=>new Response(null,{status:204}));
  const base = respond;
  respond = (url,options) => {
    if (url.includes(feeds.streamflow.workflow)) throw Error('mock transport');
    return base(url,options);
  };
  const routes = config(['delta','streamflow'],'cloudflare_primary',{streamflow:'github_primary'});
  await tick(t,{...env,TRIGGERS:routes},(file,slot,clocks,status)=>events.push([file,status]));
  assert.equal(events.length,2);
  assert.ok(events.some(([f,s])=>f===feeds.streamflow.workflow && s==='read-or-confirmation-deferred'));
  assert.ok(events.some(([f,s])=>f===feeds.delta.workflow && s==='ambiguous-defer'));
});

test('SWE native, App and Pacific DST openings agree without extending the previous slot', async () => {
  const [workflow] = readWorkflows([feeds.swe.workflow]);
  const on = workflow.on || workflow.true;
  assert.deepEqual(on.schedule,[7,23].map(h => ({cron:'7 '+h+' * * *',timezone:'America/Los_Angeles'})));
  assert.equal(on.workflow_dispatch.inputs.swe_slot.default,'');
  for (const [utc,key,hours] of [
    ['2026-12-13T15:07Z','2026-12-13-AM',16],
    ['2026-12-14T07:07Z','2026-12-13-PM',8],
    ['2027-03-14T07:07Z','2027-03-13-PM',7],
    ['2027-07-14T14:07Z','2027-07-14-AM',16],
    ['2027-11-07T06:07Z','2027-11-06-PM',9],
  ]) {
    for (const lag of [0,7]) {
      const start = Date.parse(utc), tickAt = start + lag*60000;
      const prefs = config(['swe'],lag ? 'github_primary' : 'cloudflare_primary');
      const [target] = due(prefs,tickAt);
      assert.deepEqual(target.inputs,{swe_slot:key});
      assert.equal(target.until,start+hours*3600000);
      assert.equal(opportunity(feeds.swe,target.until-1),start);
      assert.equal(opportunity(feeds.swe,target.until),target.until);
      await assert.rejects(dispatch({...target,inputs:{swe_slot:'invalid'}},'fixture'));
      await assert.rejects(dispatch({...target,inputs:{swe_slot:key,release_mode:'refresh'}},'fixture'));
      Date.now = () => target.until;
      await tick(tickAt,{...env,TRIGGERS:prefs});
      assert.deepEqual(records,[]);
    }
  }
});

test('SWE fallback accepts only completed pre-provider deferral and sends one bound intent', async () => {
  const start = Date.parse('2026-12-13T15:07Z');
  const [doc] = readWorkflows([feeds.swe.workflow]);
  const names = doc.jobs['prepare-candidate'].steps.map(s=>s.name);
  for (const outcome of ['skipped','success','missing','running','app']) {
    const r = {...row(1,0,outcome==='app',feeds.swe),workflow_id:288862661,status:'completed',
      created_at:new Date(start).toISOString(), conclusion:'success'};
    const shared = {run_id:r.id,head_sha:r.head_sha,head_branch:'main',run_attempt:1,status:'completed'};
    const steps = names.map((name,i)=>({name,conclusion:i<2?'success':'skipped',status:'completed'}));
    const build = steps.find(s=>s.name==='Build isolated Snow Pillow candidate');
    if (outcome==='missing') steps.splice(steps.indexOf(build),1);
    if (outcome==='success') build.conclusion='success';
    if (outcome==='running') r.status='in_progress';
    let sent = 0;
    simulate([r], options=>{
      assert.deepEqual(JSON.parse(options.body),{ref:'main',inputs:{swe_slot:'2026-12-13-AM'}});
      sent++;
      return new Response(null,{status:204});
    }, {total_count:2,jobs:[{...shared,name:'prepare-candidate',steps,conclusion:'success'},
         {...shared,name:'publish-to-main',steps:[],conclusion:'skipped'}]});
    Date.now = () => start+420005;
    await tick(start+420000,{...env,TRIGGERS:config(['swe'],'github_primary')},()=>{});
    assert.equal(sent, outcome==='skipped'?1:0);
  }
});
