// Diagnostic entry only. No registry-based routing or HTTP handler.
import {installation, request, run} from './github.mjs';
import {repo, repoId} from './registry.mjs';

const file = 'qa-external-trigger.yml';
const endpoint = `/repos/${repo}/actions/workflows/${file}`;

export async function prove(event, env) {
  const invoked = Date.now();
  const result = {invoked, scheduled: event.scheduledTime, status: 'inactive'};
  const config = env.PROOF;
  if (!config || Object.keys(config).sort().join() !== 'actor,window'
      || typeof config.actor !== 'string' || !/^[1-9]\d{0,18}$/.test(config.actor)
      || typeof config.window !== 'string' || !/^\d{13}\/[a-f0-9]{32}\/[a-f0-9]{64}$/.test(config.window)) return result;
  const start = Number(config.window.slice(0, 13));
  const d = new Date(start);
  const cron = `${d.getUTCMinutes()} ${d.getUTCHours()} ${d.getUTCDate()} ${d.getUTCMonth()+1} *`;
  // Cloudflare can timestamp a tick partway through its UTC minute.
  // Only normalize the event for matching. Both deadlines stay anchored to start.
  if (start % 60000 || !Number.isSafeInteger(event.scheduledTime)
      || Math.floor(event.scheduledTime / 60000) * 60000 !== start || cron !== event.cron
      || invoked < start || invoked >= start + 60000) return result;

  try {
    result.status = 'authentication-failed';
    const token = await installation(env, invoked);
    // A visible earlier run consumes this proof. Overlapping invocations can
    // still race, so verify the full native inventory independently afterwards.
    result.status = 'inventory-failed';
    const prior = await request(endpoint + '/runs?per_page=1', token);
    if (prior.total_count !== 0 || !Array.isArray(prior.workflow_runs) || prior.workflow_runs.length)
      return {...result, status: 'nonempty-inventory'};
    if (Date.now() >= start + 60000) return {...result, status: 'expired'};
    result.status = 'ambiguous';
    result.sent = Date.now();
    const answer = await request(endpoint + '/dispatches', token,
      {ref: 'main', inputs: {proof: config.window}}, 200, 16384);
    result.received = Date.now();
    if (!Number.isSafeInteger(answer.workflow_run_id) || answer.workflow_run_id <= 0) return result;
    result.id = answer.workflow_run_id;
    const row = await run(token, result.id);
    if (row.id === result.id && row.event === 'workflow_dispatch' && row.path === '.github/workflows/' + file
        && row.repository?.id === repoId && row.head_repository?.id === repoId
        && row.head_branch === 'main' && /^[a-f0-9]{40}$/.test(row.head_sha)
        && row.run_number === 1 && row.run_attempt === 1 && row.actor?.type === 'Bot'
        && String(row.actor.id) === config.actor) result.status = 'created';
  } catch {
    // Preserve the last safe stage and times. Never replay an uncertain POST.
    result.ended = Date.now();
  }
  return result;
}

export default {
  async scheduled(event, env) {
    event.noRetry?.();
    console.log(JSON.stringify(await prove(event, env)));
  },
};
