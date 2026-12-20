import {feeds, due, graceMinutes, repoId, watchdog} from './registry.mjs';
import {firstJobs, dispatch, history, installation, run} from './github.mjs';

const minute = 60000;
function visible(rows, route) {
  return rows.some(r => {
    if (r.head_branch !== 'main') return false;
    if (r.status !== 'completed') return true;
    const created = Date.parse(r.created_at);
    if (created < route.slot) return false;
    if (r.event === 'schedule') return true;
    // A completed early watchdog might cover only the primary subset.
    // The receiver authenticates its selection before touching any repair.
    if (route.workflow === watchdog && route.backup && created < route.slot + graceMinutes * minute) return false;
    return r.actor.type === 'Bot';
  });
}

// A delayed, wrong-period native schedule can finish without work just
// after the real opening. Only a positive, terminal skip can yield to the
// App. Never disregard a visible App dispatch or retry an ambiguous send.
async function sweDeferred(row, token) {
  if (row.event !== 'schedule' || row.status !== 'completed' || row.conclusion !== 'success'
      || row.workflow_id !== 288862661 || row.head_branch !== 'main') return false;
  const jobs = await firstJobs(row, token);
  const prep = jobs.find(j => j.name === 'prepare-candidate');
  const pub = jobs.find(j => j.name === 'publish-to-main');
  if (jobs.length !== 2 || !jobs.every(j => j.status === 'completed' && j.head_branch === 'main')
      || prep?.conclusion !== 'success' || pub?.conclusion !== 'skipped' || pub.steps.length) return false;
  const outcome = (name,value) => {
    const steps = prep.steps.filter(s => s.name === name);
    return steps.length === 1 && steps[0].status === 'completed' && steps[0].conclusion === value;
  };
  return outcome('Refuse an expired or unbound slot before setup','success') &&
    ['Prefer Canonical Ubuntu APT mirror with Azure fallback', 'Check finite slot and shared provider activity',
     'Build isolated Snow Pillow candidate', 'Validate and describe Snow Pillow candidate artifact',
     'Upload validated Snow Pillow publication candidate'].every(n => outcome(n,'skipped'));
}

async function wake(route, token, limit, clocks) {
  const rows = await history(route.workflow, token, route.slot);
  const seen = rows.filter(r => visible([r], route));
  if (seen.length && !(route.workflow === feeds.swe.workflow && seen.length === 1
      && await sweDeferred(seen[0], token))) return 'existing-run';
  const send = Date.now();
  if (send < clocks.scheduled || send >= limit) return 'expired-tick';
  let id;
  try {
    clocks.request = send;
    id = await dispatch(route, token);
  } catch {
    // The server may have accepted a POST whose response was lost.
    // One observation only. Never convert a missing run into retry authority.
    const after = await history(route.workflow, token, route.slot);
    return visible(after, route) ? 'ambiguous-run-visible' : 'ambiguous-defer';
  }
  const created = await run(token, id);
  if (created.id !== id || created.path !== '.github/workflows/' + route.workflow
      || created.head_branch !== 'main' || created.event !== 'workflow_dispatch'
      || created.repository?.id !== repoId || created.actor?.type !== 'Bot'
      || (route.actor && created.actor.id !== route.actor) || created.run_attempt !== 1) return 'accepted-unconfirmed';
  return 'created-' + id;
}

export async function tick(time, env, log = console.log) {
  if (!Number.isSafeInteger(time) || time <= 0) return;
  const start = Math.floor(time / minute) * minute;
  const now = Date.now();
  if (time > now) return;
  const limit = route => route.until ?? start + minute;
  let routes;
  try {
    routes = due(env.TRIGGERS, start).filter(route => now < limit(route));
  } catch {
    log('invalid-trigger-config');
    return;
  }
  if (!routes.length) return;
  let token;
  try {
    token = await installation(env, now);
  } catch {
    log('app-authentication-deferred');
    return;
  }
  await Promise.all(routes.map(async route => {
    const clocks = {scheduled: time, invoked: now};
    let status;
    try {
      status = await wake(route, token, limit(route), clocks);
    } catch {
      status = 'read-or-confirmation-deferred';
    }
    log(route.workflow, route.slot, clocks, status);
  }));
}

// No HTTP endpoint, alarm, queue consumer, mutable worker state or timer.
export default {
  scheduled(event, env) {
    event.noRetry?.();
    return tick(event.scheduledTime, env);
  },
};
