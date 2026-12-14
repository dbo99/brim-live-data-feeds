// GitHub-side admission for automated starts without a standing daily ledger.
// GitHub's run number orders even simultaneous events. Require the current
// run AND the complete lower-numbered prefix across the opportunity boundary.
import {appendFileSync, readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
import {feeds, opportunity, repo, repoId, watchdog} from './registry.mjs';
import {firstJobs, history, productionIntent, run} from './github.mjs';

// A partial App wake must not consume a native check for opted-out winds.
// Trust only a completed step on the authenticated first-attempt App run.
// No marker after interruption is ambiguous, so defer the overlapping check.
async function windSelection(row, token) {
  const jobs = await firstJobs(row, token);
  if (jobs.length !== 1 || jobs[0].name !== 'check-feeds' || jobs[0].status !== 'completed') {
    throw Error('incomplete watchdog');
  }
  const steps = jobs[0].steps;
  const gate = steps.find(s => s.name === 'Check production opportunity');
  const check = steps.find(s => s.name === 'Check coverage and dispatch repairs');
  if (gate?.conclusion !== 'success' || !check) throw Error('ambiguous watchdog');
  if (check.conclusion === 'skipped') return [];
  const prefix = 'Selected wind targets ';
  const marks = steps.filter(s => s.name.startsWith(prefix) && s.conclusion === 'success'
    && gate.number < s.number && s.number < check.number);
  if (marks.length !== 1) throw Error('missing wind selection');
  const prior = marks[0].name.slice(prefix.length).split(',');
  if (prior.some(path => !Object.values(feeds).some(f => f.producer === path))) throw Error('invalid wind selection');
  return prior;
}

// Success can mean the App arrived too late. Only the complete first-attempt
// graph can prove that neither a source check nor publication started.
async function skippedPreparation(row, token) {
  if (row.status !== 'completed' || !['success','failure'].includes(row.conclusion)) return false;
  const jobs = await firstJobs(row, token); // Binds each job to this run, attempt and source.
  const prep = jobs.find(j => j.name === 'prepare-candidate');
  const pub = jobs.find(j => j.name === 'publish-to-main');
  if (jobs.length !== 2 || !prep || !pub || prep.id === pub.id
      || jobs.some(j => !Number.isSafeInteger(j.id) || j.id < 1 || j.status !== 'completed'
        || j.head_branch !== row.head_branch)
      || prep.conclusion !== row.conclusion || pub.conclusion !== 'skipped'
      || !Array.isArray(pub.steps) || pub.steps.length) return false;

  // Match every named step in the reviewed producer, including skipped ones.
  // The YAML inventory test checks this layout. Runner post-step numbers can jump.
  const source = readFileSync(new URL('../../' + row.path, import.meta.url), 'utf8');
  const section = source.split('\n  publish-to-main:')[0];
  const names = [...section.matchAll(/^      - name: (.+)$/gm)].map(m => m[1]);
  if (names.length < 3 || names[1] !== 'Check production opportunity') return false;
  const expected = ['Set up job', ...names, 'Post ' + names[0], 'Complete job'];
  const steps = prep.steps;
  return Array.isArray(steps) && steps.length === expected.length && steps.every((s,i) => {
    const result = i === 2 ? row.conclusion : i >= 3 && i <= names.length ? 'skipped' : 'success';
    // The skipped reservoir build has no terminal marker to interpolate.
    const emptyMarker = expected[i] === 'CDEC terminal ${{ steps.cdec_build.outputs.marker }}';
    return s.status === 'completed' && s.conclusion === result
      && (s.name === expected[i] || (emptyMarker && s.name.trimEnd() === 'CDEC terminal'))
      && Number.isSafeInteger(s.number) && (i <= names.length ? s.number === i + 1 : s.number > steps[i-1].number);
  });
}

export async function decide(env, inputs, now = Date.now()) {
  const actor = env.GITHUB_ACTOR_ID;
  const manual = env.GITHUB_EVENT_NAME === 'workflow_dispatch';
  const trusted = env.BRIM_TRIGGER_ACTOR_ID;
  const bot = manual && (env.GITHUB_ACTOR.endsWith('[bot]') || (trusted && actor === trusted));
  if (bot && (!/^[1-9]\d*$/.test(trusted) || actor !== trusted)) throw Error('untrusted dispatcher');
  if (!bot && manual) return {proceed: true, automatic: false};
  if (!manual && env.GITHUB_EVENT_NAME !== 'schedule') throw Error('unsupported event');
  if (!trusted) return {proceed: true, automatic: true}; // Native installation before enrollment.
  const file = env.GITHUB_WORKFLOW_REF.split('@')[0].split('/').at(-1);
  const feed = Object.values(feeds).find(f => f.workflow === file);
  // Operator reruns keep the original schedule event. Match their actual attempt
  // to GitHub while retaining the App and CDEC first-attempt restrictions.
  const attempt = Number(env.GITHUB_RUN_ATTEMPT);
  if (!feed || ['snotel','scan','swe'].some(k => feeds[k] === feed)
      || env.GITHUB_REPOSITORY !== repo || env.GITHUB_REPOSITORY_ID !== String(repoId)
      || env.GITHUB_REF !== 'refs/heads/main'
      || !Number.isSafeInteger(attempt) || attempt < 1 || String(attempt) !== env.GITHUB_RUN_ATTEMPT
      || ((bot || feed === feeds.reservoirs) && attempt !== 1)
      || env.GITHUB_WORKFLOW_REF !== repo + '/.github/workflows/' + file + '@refs/heads/main') {
    throw Error('unexpected source');
  }
  const id = Number(env.GITHUB_RUN_ID);
  const current = await run(env.GH_TOKEN, id);
  const created = Date.parse(current.created_at);
  if (current.id !== id || current.status !== 'in_progress' || current.run_attempt !== attempt
      || current.event !== env.GITHUB_EVENT_NAME || current.head_sha !== env.GITHUB_SHA
      || current.head_branch !== 'main' || current.run_number !== Number(env.GITHUB_RUN_NUMBER)
      || current.repository?.id !== repoId || current.head_repository?.id !== repoId
      || current.path !== '.github/workflows/' + file || current.actor.id.toString() !== actor
      || (bot && current.actor.type !== 'Bot') || !Number.isFinite(created) || created > now + 30000) {
    throw Error('run identity');
  }
  const slot = opportunity(feed, created);
  let subset = [];
  if (bot) {
    if (file === watchdog) {
      const names = inputs.wind_subset.split(',');
      if (new Set(names).size !== names.length) throw Error('duplicate wind target');
      for (const key of names) {
        if (!Object.hasOwn(feeds, key) || !feeds[key].producer) throw Error('wind target');
        subset.push(feeds[key].producer);
      }
    } else {
      for (const [key, value] of Object.entries(feed.inputs)) {
        if (inputs[key] !== String(value)) throw Error('production inputs');
      }
    }
    if (created - slot > 10 * 60000 || opportunity(feed, now) !== slot) {
      return {proceed: false, automatic: true};
    }
  } else if (file === watchdog) {
    subset = Object.values(feeds).filter(f => f.producer).map(f => f.producer);
  }
  const rows = await history(file, env.GH_TOKEN, slot, id);
  const self = rows.find(r => r.id === id);
  if (self.run_attempt !== attempt || self.event !== current.event || self.actor.id !== current.actor.id
      || self.head_branch !== current.head_branch || self.run_number !== current.run_number
      || self.created_at !== current.created_at
      || self.head_sha !== current.head_sha || self.workflow_id !== current.workflow_id) throw Error('snapshot');
  let inspections = 0;
  for (const r of rows) {
    if (r.run_number >= current.run_number || r.head_branch !== 'main') continue;
    if (Date.parse(r.created_at) < slot) continue;
    const app = r.event === 'workflow_dispatch' && String(r.actor.id) === trusted;
    if (r.event === 'workflow_dispatch' && r.actor.type === 'Bot' && !app) throw Error('untrusted dispatcher');
    if (!bot && !app) continue; // Native-to-native and ordinary manual policy remain local.
    if (r.event === 'workflow_dispatch') {
      if (app && r.actor.type !== 'Bot') throw Error('ambiguous actor');
      if (++inspections > 3) throw Error('inspection limit');
      if (app && file === watchdog) {
        const previous = await windSelection(r, env.GH_TOKEN);
        subset = subset.filter(path => !previous.includes(path));
        if (subset.length) continue;
      } else if (app) {
        if (await skippedPreparation(r, env.GH_TOKEN)) continue;
      } else if (!await productionIntent(r, env.GH_TOKEN)) continue;
    }
    return {proceed: false, automatic: true};
  }
  return {proceed: true, automatic: true, subset: subset.join(',')};
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  try {
    const event = JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH, 'utf8'));
    const result = await decide(process.env, event.inputs ?? {});
    const lines = Object.entries(result).map(([k,v]) => k + '=' + v).join('\n');
    appendFileSync(process.env.GITHUB_OUTPUT, lines + '\n');
    console.log(result.proceed ? 'Opportunity accepted for local checks' : 'Duplicate or stale opportunity');
  } catch {
    console.error('Automated opportunity deferred: missing or inconsistent run evidence');
    process.exitCode = 1;
  }
}
