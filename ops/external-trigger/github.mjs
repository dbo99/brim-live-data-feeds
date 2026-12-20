import {sweIntent, feeds, repo, repoId, watchdog} from './registry.mjs';

const targets = new Set(Object.values(feeds).map(f => f.workflow));
const base = `/repos/${repo}/actions`;
const bytes = new TextEncoder();
const b64 = data => btoa(String.fromCharCode(...new Uint8Array(data)))
  .replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
const encode = data => b64(bytes.encode(JSON.stringify(data)));

export async function jwt(env, now) {
  if (typeof env.APP_ID !== 'string' || !/^[1-9]\d{0,18}$/.test(env.APP_ID)) throw Error('app identity');
  const pem = /^-----BEGIN PRIVATE KEY-----\s+([A-Za-z0-9+/=\s]+)-----END PRIVATE KEY-----\s*$/.exec(env.APP_KEY);
  if (!pem) throw Error('PKCS8 required');
  const key = await crypto.subtle.importKey('pkcs8', Uint8Array.from(atob(pem[1]), c => c.charCodeAt(0)),
    {name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256'}, false, ['sign']);
  const seconds = Math.floor(now / 1000);
  const claims = {iat: seconds - 60, exp: seconds + 300, iss: env.APP_ID};
  const message = encode({alg: 'RS256', typ: 'JWT'}) + '.' + encode(claims);
  return message + '.' + b64(await crypto.subtle.sign(key.algorithm.name, key, bytes.encode(message)));
}

// No response body, URL from GitHub, key material or exception text is logged.
export async function request(path, token, body, expected = 200, limit = 1048576) {
  const response = await fetch('https://api.github.com' + path, {
    method: body ? 'POST' : 'GET', redirect: 'manual', signal: AbortSignal.timeout(8000),
    headers: {Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json',
      'User-Agent': 'brim-feed-trigger', 'Content-Type': 'application/json', 'X-GitHub-Api-Version': '2026-03-10'},
    body: body && JSON.stringify(body),
  });
  // Workers supports manual redirects. Reject every redirect without following it.
  if ((response.status >= 300 && response.status < 400) || response.status !== expected || Number(response.headers.get('content-length')) > limit) {
    await response.body?.cancel();
    throw Error('unexpected response');
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', {fatal: true});
  let text = '';
  for (;;) {
    const {value, done} = await reader.read();
    if (done) return JSON.parse(text + decoder.decode());
    limit -= value.byteLength;
    if (limit < 0) {
      await reader.cancel();
      throw Error('oversized response');
    }
    text += decoder.decode(value, {stream: true});
  }
}

export async function installation(env, now) {
  if (typeof env.INSTALLATION_ID !== 'string' || !/^[1-9]\d{0,18}$/.test(env.INSTALLATION_ID)) throw Error('installation identity');
  const result = await request(`/app/installations/${env.INSTALLATION_ID}/access_tokens`,
    await jwt(env, now), {repository_ids: [repoId], permissions: {actions: 'write'}}, 201, 16384);
  if (typeof result.token !== 'string' || !result.token || !(Date.parse(result.expires_at) > now + 60000)
      || result.permissions?.actions !== 'write'
      || (result.permissions.metadata && result.permissions.metadata !== 'read')
      || Object.keys(result.permissions).some(p => !['actions', 'metadata'].includes(p))
      || (result.repositories && (result.repositories.length !== 1 || result.repositories[0].id !== repoId))) {
    throw Error('unexpected installation scope');
  }
  return result.token;
}

function workflow(file) {
  if (!targets.has(file)) throw Error('unreviewed target');
  return base + '/workflows/' + file;
}

export async function dispatch(route, token) {
  const target = workflow(route.workflow);
  const inputs = route.inputs;
  const preset = route.workflow === feeds.swe.workflow
    ? {swe_slot:sweIntent(route.slot)}
    : Object.values(feeds).find(f => f.workflow === route.workflow).inputs;
  if (route.workflow === watchdog) {
    const names = inputs.wind_subset.split(',');
    if (Object.keys(inputs).length !== 1 || new Set(names).size !== names.length
        || names.some(k => !Object.hasOwn(feeds,k) || !feeds[k].producer)) throw Error('wind subset');
  } else if (Object.keys(inputs).length !== Object.keys(preset).length
      || Object.entries(preset).some(([k,v]) => inputs[k] !== v)) {
    throw Error('unexpected production inputs');
  }
  const result = await request(target + '/dispatches', token,
    {ref: 'main', inputs: route.inputs}, 200, 16384);
  if (!Number.isSafeInteger(result.workflow_run_id) || result.workflow_run_id < 1) throw Error('ambiguous dispatch');
  return result.workflow_run_id;
}

// Read an unfiltered contiguous prefix, including other branches. A missing
// predecessor, unstable page, or window wider than our cap is a deferral.
export async function history(file, token, since, currentId = null) {
  const rows = [];
  const ids = new Set();
  let count;
  for (let page = 1; page <= 2; page++) {
    const data = await request(workflow(file) + `/runs?per_page=30&page=${page}`, token);
    count ??= data.total_count;
    if (!Number.isSafeInteger(count) || count < 1 || data.total_count !== count
        || !Array.isArray(data.workflow_runs) || data.workflow_runs.length !== Math.min(30, count-rows.length)) break;
    for (const r of data.workflow_runs) {
      const prev = rows.at(-1);
      if (!Number.isSafeInteger(r.id) || r.id < 1 || ids.has(r.id)
          || !Number.isSafeInteger(r.run_number) || r.run_number < 1 || !Number.isFinite(Date.parse(r.created_at))
          || r.repository?.id !== repoId || r.head_repository?.id !== repoId
          || r.path !== '.github/workflows/' + file || !r.head_branch || !r.status || !r.event
          || !Number.isSafeInteger(r.actor?.id) || !r.actor.type || !r.workflow_id || !r.run_attempt
          || !/^[0-9a-f]{40}$/.test(r.head_sha)
          || (prev && (r.workflow_id !== prev.workflow_id || r.run_number !== prev.run_number - 1
              || Date.parse(r.created_at) > Date.parse(prev.created_at)))) throw Error('inconsistent runs');
      rows.push(r);
      ids.add(r.id);
    }
    const last = rows.at(-1);
    if (currentId && !ids.has(currentId)) continue;
    if (Date.parse(last.created_at) < since || last.run_number === 1) return rows;
  }
  throw Error('incomplete history');
}

export async function run(token, id) {
  if (!Number.isSafeInteger(id) || id < 1) throw Error('invalid run');
  return request(base + '/runs/' + id, token);
}

export async function firstJobs(row, token) {
  const data = await request(base + '/runs/' + row.id + '/attempts/1/jobs?per_page=30', token);
  if (row.run_attempt !== 1 || data.jobs.length !== data.total_count || !data.jobs.length
      || data.jobs.some(j => j.run_id !== row.id || j.head_sha !== row.head_sha || j.run_attempt !== 1)) {
    throw Error('unbound manual jobs');
  }
  return data.jobs;
}

// A successful manual forecast job that positively skipped this step is a
// diagnostic. Missing or ambiguous manual history never authorizes a wake.
export async function productionIntent(row, token) {
  const prep = (await firstJobs(row, token)).filter(j => j.name === 'prepare-candidate');
  if (prep.length !== 1 || prep[0].conclusion !== 'success') return true;
  const checks = prep[0].steps.filter(s => s.name === 'Check production opportunity');
  return checks.length !== 1 || checks[0].conclusion !== 'skipped';
}
