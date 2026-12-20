// Only the reviewed production entries below can supply dispatch arguments.
// Slots are starting opportunities, never proof of admission or delivery.
export const repo = 'dbo99/brim-live-data-feeds';
export const repoId = 1247282299;
export const watchdog = 'check-wind-feeds.yml';
export const graceMinutes = 7;
const pacific = 'America/Los_Angeles';
const hours = (stride, start = 0) => Array.from({length: 24 / stride}, (_, i) => start + i * stride);
const slots = (hours, minute) => hours.map(hour => hour * 60 + minute);
const at = (hour, minute) => hour * 60 + minute;
const build = (name, times, inputs = {}, zone = 'UTC') =>
  ({workflow: `build-${name}.yml`, times, inputs, zone});
const wind = producer => ({
  workflow: watchdog, producer: `build-${producer}.yml`, zone: 'UTC', inputs: {},
  times: hours(1).flatMap(h => [5, 20, 35, 50].map(m => at(h, m))),
});

export const feeds = {
  snotel: build('snotel-sms-current-wy', [at(13,37), at(18,11)], {window_end: ''}),
  scan: build('scan-soil-moisture-latest', [at(14,30), at(19,43)],
              {acquire_only: false, source_cutoff_date: ''}),
  swe: build('snow-pillow-latest', [at(7,7), at(23,7)], {}, pacific),
  reservoirs: build('cdec-reservoir-feed', slots(hours(3), 29)),
  streamflow: build('usgs-streamflow-latest-ca', slots(hours(4), 23)),
  groundwater: build('usgs-groundwater-latest-ca', [at(13,41)]),
  asos: wind('asos-awos-wind-latest'),
  hrrr: wind('hrrr-wind-latest'),
  gfs: wind('gfs-wind-latest'),
  nbm: wind('nbm-wind-guidance-latest'),
  cocorahs: build('cocorahs-daily-precip-feed', slots(hours(8), 37)),
  qpf: build('nbm-qpf', [...slots(hours(6,2),18), ...slots(hours(6,3),10)], {cycle_utc: ''}),
  winter: build('winter-storm-levels', [...slots(hours(6,2),8), ...slots(hours(6,2),54)], {publish: true}),
  cnrfc: build('major-water-supply-basin-forecasts', [at(10,56), at(16,56)],
               {publish: true, logical_slot: ''}, pacific),
  cbrfc: build('cbrfc-major-water-supply-forecasts', [at(8,14)], {publish: true}, pacific),
  delta: build('delta-ops-daily-summary', [at(9,30), at(10,30)],
               {gmail_canary: false, canary_source_sha: ''}, pacific),
};

const clock = new Intl.DateTimeFormat('en-GB', {
  timeZone: pacific, hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
function minute(zone, ms) {
  if (zone === 'UTC') {
    const d = new Date(ms);
    return at(d.getUTCHours(), d.getUTCMinutes());
  }
  const [hour, min] = clock.format(ms).split(':').map(Number);
  return at(hour, min);
}

// No Pacific route starts during a repeated or nonexistent hour. Search by
// absolute hour to cross 23/25-hour days without a guessed UTC offset.
export function opportunity(feed, ms) {
  if (!Number.isFinite(ms)) throw Error('invalid clock');
  const hour = Math.floor(ms / 3600000) * 3600000;
  for (let i = 0; i <= 25; i++) {
    const start = hour - i * 3600000;
    const local = minute(feed.zone, start);
    const matches = feed.times.filter(t => t >= local && t < local + 60 && start + (t-local)*60000 <= ms);
    if (matches.length) return start + (Math.max(...matches) - local) * 60000;
  }
  throw Error('undefined opportunity');
}

const civil = new Intl.DateTimeFormat('en-CA', {
  timeZone: pacific, year: 'numeric', month: '2-digit', day: '2-digit',
});
export function sweIntent(slot) {
  if (!Number.isSafeInteger(slot) || slot % 60000 || opportunity(feeds.swe,slot) !== slot) {
    throw Error('invalid SWE opening');
  }
  const parts = Object.fromEntries(civil.formatToParts(slot).map(p => [p.type,p.value]));
  const period = minute(pacific, slot) === feeds.swe.times[0] ? 'AM' : 'PM';
  return parts.year + '-' + parts.month + '-' + parts.day + '-' + period;
}

const modes = new Set(['off', 'cloudflare_primary', 'github_primary']);
export function due(config, tick) {
  if (config === undefined) return [];
  const {enroll, overrides} = config;
  if (!modes.has(config.default) || !Array.isArray(enroll) || !overrides || Array.isArray(overrides)
      || typeof overrides !== 'object' || new Set(enroll).size !== enroll.length
      || Object.keys(config).some(k => !['default', 'enroll', 'overrides', 'actor'].includes(k))
      || enroll.some(k => typeof k !== 'string' || !Object.hasOwn(feeds,k))
      || Object.keys(overrides).some(k => !enroll.includes(k) || !modes.has(overrides[k]))) {
    throw Error('invalid configuration');
  }
  const routes = new Map();
  for (const name of enroll) {
    const mode = overrides[name] ?? config.default;
    if (mode === 'off') continue;
    const feed = feeds[name];
    // Exactly one tick per opportunity. No late catch-up or restart scan.
    const slot = tick - (mode === 'github_primary' ? graceMinutes : 0) * 60000;
    if (!feed.times.includes(minute(feed.zone, slot))) continue;
    const route = routes.get(feed.workflow) ?? {...feed, names: [], slot};
    if (['snotel', 'scan', 'swe'].includes(name)) {
      if (!Number.isSafeInteger(config.actor) || config.actor < 1) throw Error('missing bot identity');
      route.actor = config.actor;
      if (name === 'swe') {
        route.inputs = {swe_slot: sweIntent(slot)};
        // A native lead cannot extend a grant. The next Pacific opening
        // can be seven, eight, nine or sixteen absolute hours away.
        for (let h = 1; h <= 16; h++) {
          const next = slot + h * 3600000;
          if (feed.times.includes(minute(pacific, next))) {
            route.until = next;
            break;
          }
        }
        if (!route.until) throw Error('missing SWE closing edge');
      } else {
        const current = minute(feed.zone, slot);
        const next = feed.times.find(t => t > current) ?? feed.times[0] + 1440;
        route.until = tick + (next - current) * 60000;
      }
    }
    route.names.push(name);
    routes.set(feed.workflow, route);
  }
  const group = routes.get(watchdog);
  if (group) {
    // Coalesce all targets due now. Mixed preferences can produce a second,
    // disjoint cohort only after the native grace period.
    group.backup = tick !== group.slot;
    group.inputs = {wind_subset: group.names.sort().join(',')};
  }
  return [...routes.values()];
}
