import {due, graceMinutes, repoId, watchdog} from './registry.mjs';
import {dispatch, history, installation, run} from './github.mjs';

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

async function wake(route, token, limit, clocks) {
  const rows = await history(route.workflow, token, route.slot);
  if (visible(rows, route)) return 'existing-run';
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
