# Publishing and operations

This runbook describes current GitHub Actions publication, last-known-good
behavior, incident response, rollback and recovery for the public live-feed
repository.

Established feeds use their approved schedules for acquisition, validation and
publication. A finite feed also needs every clearance and admission check
required for its slot. The maintainer separately authorizes source promotion,
manual production intervention, changes in scope or spend, and rollback.

Baseline audited: 2026-07-24; the audited commit is recorded in
[README.md](README.md).
Publication/governance reconciliation: 2026-09-09 UTC against `febf1cae`
(after PRs #43 and #44). Product acceptance details remain in
[PRODUCTS.md](PRODUCTS.md) and [BRIM_CONSUMER_CONTRACT.md](BRIM_CONSUMER_CONTRACT.md).

## Official publication architecture

The official product has two stages:

1. Each admitted acquisition workflow retrieves, transforms and validates
   data in a read-only `prepare-candidate` job, then delegates a validated,
   run-local candidate artifact to a separate `main`-authorized
   `publish-to-main` job for bounded fresh-main reconciliation.
2. GitHub Pages separately deploys `main:/docs`.

The public URL is `https://dbo99.github.io/brim-live-data-feeds/`.

A successful product commit and a successful Pages deployment are related but
not the same event. During a Pages delay or failure, Git `main` may contain a
newer product than the hosted site.

### SCAN and SWE Pages records

Only these two workflows opt into `--release-record` with their fixed
[product paths](PRODUCTS.md). Preparation and acquisition receipts still
cover five SCAN or four SWE files. The shared publisher validates fresh
main, reconciles the candidate, validates the final product, then stages
and verifies the record with the core changes in one commit. A push race
permits one fresh reconciliation and regeneration. Same or stale inputs
leave every byte alone even if the initial record is missing. Investigate
a malformed or mismatching record before proceeding.

New ordinary commits require at least one changed core file plus exactly
the matching record. Immediate SWE readback and successor admission check
the committed blobs, generation, provider state, event, run, attempt and
transaction parent. SCAN authenticates these at its rolling anchor. Both
retain core-only generation discovery and old receipt meanings. Bind the
helper in the new execution sources and settle the three standing feeds
before switching versions. Historical CDEC evidence requires the exact
reviewed closure for its era, including evidence of any absent helper.

Prefer the next ordinary new publication for first
availability. Check the Pages deployment and compare served bytes with
the accepted commit before claiming delivery.

The optional record-only route requires separate owner approval for each
target. Only a first-attempt owner dispatch on main may select
`release_mode=certify-existing`. Supply `certification_approval` as JSON
with exactly `product_id`, `release_source_sha`, `certified_data_sha`
and the complete ordered `files` inventory of path, bytes and SHA-256.
Leave acquisition inputs at defaults. The source must be the event commit
and the accepted data revision must be on its first-parent main history.
The shared publication job skips acquisition and candidate transfer. It
verifies the core bytes and lineage again on every attempt, then publishes
only the missing record. An equivalent record is a no-op. Stop on changed
core history or bindings. Retain the approval and job identity privately.
Acquisition run fields are null and all spending and restrictions persist.

The successful publisher step records a digest of the verified request,
run and outcome in the following step name, along with the approved anchor
and resulting or matching commit. History replay checks that native step,
owner, source, skipped preparation, empty artifact inventory and exact Git
bytes. Missing or ambiguous evidence stops recognition. A record-only
commit never moves the product anchor or restores a charged allowance.

## Branch-safe writer behavior

The scheduled production writers share these publication controls:

- support schedules and manual dispatch;
- allow their isolated `prepare-candidate` jobs to run concurrently;
- grant preparation `contents: read` and grant `contents: write` only to the
  publisher. The soil admission jobs also read Actions history where required.
- serialize only `publish-to-main` through `brim-live-main-publish`, with
  `cancel-in-progress: false` and `queue: max`;
- follow their documented checkout/ref contract with full history;
- preserve product-specific validation and last-known-good behavior.

After the publisher job enters the queue, [`scripts/main_publisher.py`](../scripts/main_publisher.py)
checks candidate inventory, hashes and source identity, fetches current
`origin/main`, and creates a detached temporary transaction worktree at that tip.
The product callback validates and reconciles the candidate with that current
product. Fixed-file candidates use integrity metadata schema 1; candidates with
owned target roots use schema 2. Neither is a common public feed schema.

Only a product-classified new candidate can advance the product. Same/stale
candidates are no-ops according to the product callback; ambiguous identity or
invalid state fails. The workflow supplies static `--allowlist` paths and, for
rolling products, `--owned-root` boundaries. Candidate metadata cannot expand
that ownership. The publisher checks changes before staging, stages only those
paths, validates the staged product, and issues an ordinary non-force
`HEAD:refs/heads/main` push. See the concurrency section for the bounded retry.

### Checkout and source identity

Record the event SHA, actual preparation checkout, publisher callback source
and fresh-main transaction base. The checkout patterns differ by writer.

| Writers | Preparation checkout | Publisher callback/provenance checkout |
|---|---|---|
| CDEC, CoCoRaHS, ordinary Delta, streamflow, groundwater, ASOS/AWOS, snow | `github.ref` with full history | Event `github.sha`; candidate metadata carries `GITHUB_SHA` |
| SCAN, SNOTEL SMS and the retained publication bridges | Exact event `github.sha` | Event-pinned callbacks and product-specific source checks |
| CNRFC, CBRFC, GFS, HRRR, NBM wind, NBM QPF, Winter Storm Levels | `main` for schedules; `github.ref_name` for manual runs, with full history | Actual preparation HEAD recorded as `source-sha`, then used for metadata, checkout and publisher `GITHUB_SHA` |

Except for Delta's diagnostic checkout output, the first group does not record
preparation HEAD separately. Delta's explicit nonpublishing Gmail canary checks
out the event SHA and requires approved input = event = checkout before email
access. Its ordinary publication path still uses event-SHA metadata/callbacks.
If the branch
advances after the event, its candidate code and event-SHA callbacks can differ.
Fresh-main reconciliation does not prove those code versions match. Investigate
that distinction during source-related failures; extending recorded build-SHA
binding is a separate workflow change, not an implemented universal guarantee.

Consequences:

- Scheduled events run from the default branch and can update official
  `main`.
- Manual dispatch can target a feature branch for candidate or dry-run evidence.
- A feature-branch run cannot update `main` through the writer's push command.
- GitHub Pages publishes only `main:/docs`, so feature-branch products are not
  official hosted products.
- No producer workflow runs on `pull_request`.

## Maintainer authority and repository settings

David approves merges, manual production dispatches and reruns, changes to
scheduled authority and official rollback. A run inside standing authority uses
the deployed policy. The wind watchdog may dispatch its named wind jobs under
its own reviewed rules. Contributors need explicit authority to intervene.

Human access, automation identities, the dated GitHub ruleset verification and
compatible settings guidance are owned by
[SECURITY.md](../SECURITY.md#repository-access-and-branch-controls). Public read
access is not write access. A Git commit cannot change or verify hosting-platform
settings, and blanket PR/check/update requirements can block scheduled writers.

## Concurrency, cancellation and queueing

Production writers have no top-level workflow concurrency group. Their
read-only preparation jobs may overlap because each candidate and its integrity
metadata remain isolated to one workflow run and cross the job boundary only as
a short-lived artifact.

Every `publish-to-main` job uses the constant repository-wide group
`brim-live-main-publish` with `cancel-in-progress: false` and `queue: max`.
This group serializes publication. A feed can separately serialize its own
provider preparation where required. After entering the publish group, each
publisher fetches fresh `origin/main`, reconciles its own candidate against that state,
stages only its declared product paths, and pushes normally to `main`.

A non-fast-forward rejection receives exactly one retry: fetch fresh `main`,
create a new transaction, rerun candidate validation, product reconciliation and
staged validation, and try a new ordinary push if the product is still new.
This separately implemented recovery design supersedes the older
reject-on-first-advance behavior. It never pulls, merges, rebases or force-pushes
the rejected generated commit. A second race, non-race push error, unexpected
path or validation failure stops; there is no third attempt or broader recovery
fallback. A rejected attempt makes no remote update.

`queue: max` retains multiple pending publication jobs instead of replacing an
existing pending publisher. Ordering should not be treated as a data guarantee;
fresh-main reconciliation is required for each publisher in the order it
actually enters the group.

The HRRR sandbox and wind watchdog use separate groups and
`cancel-in-progress: true`; they are safe to supersede because they do not
directly publish product commits. The groundwater preview has no production
write permission.

## R runtime setup

The R-based writers, HRRR sandbox, groundwater preview and soil synthetic QA
use the repository-owned
[`setup-r-hardened`](../.github/actions/setup-r-hardened/action.yml) composite
action. It fixes the hosted runtime at R `4.6.1`, the version demonstrated by
healthy recent `ubuntu-24.04` runs, and makes at most three
`r-lib/actions/setup-r@v2` attempts with 5- and 15-second backoff.

An exact version does not remove r-hub from `setup-r`: the action still requests
`api.r-hub.io/rversions/resolve/4.6.1/...` to obtain the platform package URL.
The bounded attempts materially reduce a transient resolver single point but do
not make a sustained r-hub outage successful. The floating `release` alias is
not used because it would also permit an unreviewed runtime change.

APT hardening is a separate layer. Each affected job still runs
`scripts/configure_apt_mirror_order.sh` before R setup; the helper, subsequent
`apt-get` commands, and product package declarations are unchanged. An R
resolver failure should not be classified as an Ubuntu mirror failure merely
because `setup-r` later performs package-system work after resolution succeeds.

Advance the R runtime deliberately in one reviewed change: identify the target
release, verify its Ubuntu 24.04 package and repository-wide dependency/test
compatibility, update the single composite-action pin, and use the minimum
hosted canary described by the change. Do not change workflows back to
`release` or add an automated floating-version updater.

## Scheduled and manual execution

The optional [external trigger](../ops/external-trigger/README.md) uses
ordinary main dispatch. Its checked-in configuration is inactive. Native
schedules remain enabled. A signal creates no extra daily allowance or
entitlement to republish. For non-daily producers, the main preparation
step reconciles overlapping automated requests before setup. A skipped
opportunity is not a successful source check. The wind watchdog remains the
only external entry for wind repair and queues checks without cancellation.

The standing SNOTEL SMS policy `snotel-standing-3` uses
`daily_release_utc` set to the next primary (`13:37`), capped at Pacific
midnight at the water-year boundary. Keep the 13:37 UTC opening, the authenticated slot day,
preceding completed source day, 90-minute preparation and 25-minute
publication margins, and actual job reserves. A queued event cannot cross
into a new slot. Finite terms keep their original explicit release clocks.
A source transition must retain the predecessor binding and any verified
`prior_gate_source` required for provider-free refusal history.

For a settled standing rebind, set the first start after the outgoing
opportunities. Verify the predecessor source and policy digest against
the delivering run and publication subject. A pre-start duplicate must
match that entire operating source, the delivered slot and the skipped
build and publication graph, with no artifacts. A failed build requires
its original policy-bound terminal log and empty artifact inventory.
Charge its original day. Neither outcome advances the predecessor.

SNOTEL SMS publication has a 20-minute job limit. Count setup from the
authenticated job start, allow up to ten minutes for it and reserve ten
minutes for completion. The 25-minute remaining-slot check still applies.

A completed preparation and upload followed by failure at publication
admission can be charged without advancing the product. Require the exact
skipped publish and acknowledgment steps, original terminal and upload
proofs, matching source, parent, catalog and complete spending. A missing
recent artifact or conflicting evidence holds admission. The two-day upload
can expire without refunding spent attempts. For a source transition before
a successor lands, bind the outgoing reviewed commit and policy digest as
`prior_unpublished.source` and `prior_unpublished.policy_sha256`. These
authenticate history only. If an intervening provider-free gate refusal
used that source, also include it in `prior_gate_source` and verify the
skipped-build graph and empty artifact list. Remove the binding on settlement beyond that
history. Never rerun an acquisition to deliver its saved files.

SWE opens at 07:07 and 23:07 America/Los_Angeles. These two slots require
a separate source-bound authority. Each closes at the next Pacific opening,
with strictly more than 80, 50 and 20 minutes left at start, acquisition
and publication. Use actual elapsed time across daylight transitions.
An event created before 07:07 belongs to the preceding evening. Delayed
native cron must match the open period. The App supplies its exact slot.
Leave the slot input empty for an ordinary manual refresh.

The evening query includes its provisional Pacific date. The next morning
rechecks that same date. Preserve native source dates and coverage tests.
The September 30 evening has only 53 minutes before rollover. October 1
morning would query the preceding water year. Defer both without spending.
Do not start the new water year on an unsupported predecessor.

One first attempt per slot is shared across routes. Keep the 32 NRCS and
288 CDEC request caps, 4 MiB per response and 64 MiB total per slot.
Two slots permit at most 64 NRCS and 576 CDEC requests and 128 MiB per
intended date. Count an authenticated charged build interval against each
Pacific date touched. Refuse a third physical start. Verify even a skipped
run before treating it as unspent. Failure and no-change receipts consume
the slot. Ambiguous spending or unresolved provider directives cannot grant
a retry. CDEC exclusion and exact-ticket accounting still apply independently.

On a repeated cutoff, compare validated source features and full traces.
Build clocks and elapsed age alone leave canonical bytes unchanged. Changed
observations, substantive quality changes and valid provider recovery can
publish. Use run history and the slot-bound receipt for a successful check
without a product change. Preserve the observation and last-good timestamps.

Schedules are owned by the workflow files and summarized in
[PRODUCTS.md](PRODUCTS.md). Treat cron as an opportunity. Measure actual event
creation, runner start and remaining time for collection, validation, publication
and delivery. Apply the feed's provider checks at the spending boundary.
An expired slot stays closed. Supported recovery includes the publisher's one
fresh-main race retry and a product's explicitly authorized fallback or later
full-prefix acquisition.

SCAN scheduled runs 150–163 were created 289–675 minutes after the nominal
14:30 UTC slot. In a sample of 69 runs under the former three-slot SWE schedule,
68 were created more than 25 minutes after the closest preceding slot. These
are creation delays. Runner startup and the time needed to finish are additional.
Use these observations when reviewing future windows. Existing deadlines still apply.

For a metered feed, authenticate the predecessor and reconcile the run, attempt,
step outcomes and receipts. Record a pre-reservation skip as no-spend only when
the evidence proves it. A reservation with missing accounting remains uncertain.
Preserve last-good and stop for reconciliation whenever the feed's policy
requires it. A run-number gap or green job alone cannot authorize another spend.

Every production publisher job is gated to `main`; a feature-branch dispatch
can produce runner/artifact evidence but cannot push even to that feature branch.
Most writers have no separate confirmation input. A manual run on `main` can
publish after its gates pass. CNRFC, CBRFC and Winter Storm Levels expose a
`publish` boolean that defaults false and use temporary dry-run output. No
production publisher job declares a GitHub Environment approval gate. Operators
need David's approval for manual production intervention. Approved scheduled
events proceed under the corresponding feed's controls.

Winter Storm Levels also runs at two guarded UTC offsets for each selected NBM
00/06/12/18 cycle:

- primary: 02:08, 08:08, 14:08 and 20:08 (+128 minutes);
- fallback: 02:54, 08:54, 14:54 and 20:54 (+174 minutes).

The primary and fallback use the same producer discovery/completeness semantics
through an inventory-only preflight. `NEW_CYCLE` continues to the full producer
and normal official publication path. `SOURCE_NOT_READY` and `NO_NEW_CYCLE` are
successful guarded no-ops; the fallback is therefore normally expected to
no-op after primary success. `SOURCE_ERROR` fails visibly without starting the
producer. There is no internal polling. Manual `publish: true` on `main` uses
the same guard, while manual `publish: false` preserves diagnostic current-cycle
rebuild behavior.

The seeded NBM QPF workflow has primary attempts at 02:18, 08:18,
14:18 and 20:18 (+138 minutes) with fallbacks at 03:10, 09:10, 15:10 and 21:10
(+190 minutes). The primary remains ten minutes behind the established Snow
Levels source-readiness probe, while the fallback avoids the start-of-hour
high-load period. Manual dispatch and official publication remain maintainer
decisions.

Before any manual writer dispatch, the operator must record:

- reason and expected product;
- selected branch/ref;
- whether the intent is feature-branch evidence or official publication;
- current official product health;
- expected artifact and product paths;
- approval for official publication;
- how success and failure will be verified.

The wind watchdog reads wind manifests/state and may dispatch ASOS/AWOS, GFS,
HRRR, or NBM writers on the selected ref when checks indicate a repair is
needed. It does not itself commit or publish repository data. A manual watchdog
run on a feature branch can therefore initiate feature-branch writers.

Before dispatching a stale product, the watchdog queries that target workflow's
runs on the selected branch. It suppresses repair when an equivalent run is
queued, requested, waiting, pending, or in progress, or when a successful run
completed less than 15 minutes earlier. A completed manual dispatch, including
a failed repair, also starts the 15-minute cooldown. A recently failed, timed-out
or cancelled watchdog defers a new POST for that same interval because its
previous dispatch may already have been accepted. Before repair, the
watchdog checks active states for the writer across refs. Incomplete or
conflicting state withholds dispatch.

On `main`, the watchdog allows a future scheduled opportunity 10 minutes of
grace for GFS and HRRR and 15 minutes for ASOS and NBM. Once that slot is due,
the watchdog uses recorded run activity, feed freshness and coverage. Its own
cron can also arrive late. Repair can begin only when GitHub runs the watchdog.

The run-history GET has three bounded attempts. If all fail, the watchdog logs
`STALE_SUPPRESSED_RUN_STATE_UNAVAILABLE`, withholds that product's dispatch, and
fails visibly so a later scheduled watchdog can retry. The dispatch POST is not
automatically retried: a timeout can be ambiguous after GitHub accepts the
request, and blindly repeating it could create the duplicate the guard is meant
to prevent. Normal results use `HEALTHY_NO_ACTION`, `STALE_DISPATCHED`,
`STALE_SUPPRESSED_ACTIVE_RUN`, `STALE_SUPPRESSED_RECENT_RUN`, or
`STALE_SUPPRESSED_IMMINENT_SCHEDULE` and include bounded run or schedule detail.

## Sandbox and preview

### HRRR sandbox

`.github/workflows/build-hrrr-wind-sandbox.yml` is manual, uses
`contents: read`, writes debug/QA output, and uploads `hrrr-wind-sandbox`. It
has no Git publication step.

### Groundwater preview

`.github/workflows/preview-usgs-groundwater-candidates.yml` is weekly/manual,
uses `contents: read`, writes a review artifact, and does not update the
candidate index or official groundwater product.

Sandbox/preview artifacts are evidence, not official products. Copying their
contents into `docs/data` is a separate publication change requiring review.

## Actions artifact inventory

Artifacts are temporary run evidence, not official products or an independent
durable backup. Default retention is controlled by repository/platform settings
and can change. Git publication and Pages deployment remain separate stages.

| Artifact | Producing workflow/platform | Purpose | Baseline retention |
|---|---|---|---|
| `asos-awos-wind-qa` | ASOS/AWOS production workflow | Build QA and diagnostics | Default/observed repository retention, approximately 90 days |
| `gfs-wind-qa` | GFS production workflow | Build QA and diagnostics | Default/observed repository retention, approximately 90 days |
| `hrrr-wind-qa` | HRRR production workflow | Build QA evidence | Explicit 14 days |
| `nbm-wind-guidance-qa` | NBM production workflow | Build QA evidence | Explicit 14 days |
| `hrrr-wind-sandbox` | HRRR sandbox workflow | Nonproduction review output | Explicit 14 days |
| `usgs-groundwater-candidate-discovery-preview` | Groundwater preview workflow | Nonproduction candidate-discovery review | Explicit 30 days |
| `major-water-supply-basin-forecasts-qa` | CNRFC forecast writer | Per-page retrieval/parser and acceptance diagnostics; no source-page bodies | Explicit 14 days |
| `cbrfc-major-water-supply-forecasts-qa` | CBRFC Colorado River forecast writer | Three-record point/list/dashboard and Lake Mead Local current/archive-evidence retrieval, parser and per-family acceptance diagnostics; dry-run payload when applicable; no source bodies | Explicit 14 days |
| `winter-storm-levels-qa` | Winter Storm Levels writer | Complete manifest/GeoJSON bundle and browser QA when a build starts; concise inventory-preflight diagnostics for guarded no-build outcomes; no full GRIB files | Explicit 14 days |
| Product-specific `*-candidate-<run>-<attempt>` | Scheduled product writers, with exact prefixes in their upload/download steps | Validated product candidate plus inventory/hash/source metadata crossing the prepare/publish boundary; metadata is artifact-only, not secret or a public feed envelope | Explicit 2 days |
| `nbm-qpf-qa-<run>-<attempt>` | Seeded NBM QPF workflow | R producer preflight and validation diagnostics; no official publication status | Explicit 14 days |
| `github-pages` | GitHub-controlled Pages deployment | Platform deployment bundle, not a feed product | Observed short platform retention, approximately one day at the audit baseline |

An Actions artifact may disappear while its associated Git commit remains.
Conversely, a successful QA artifact does not prove that Git publication or Pages
deployment completed.

## Current QA gates

The repository has product-specific, not universal, QA:

- ASOS requires a minimum feature count and valid recent wind observations.
- CDEC validates usable latest/daily storage and minimum parsed coverage. Its
  product publisher revalidates feature/count/time/geometry invariants before
  artifact creation and after fresh-main staging, and proves artifact hashes and
  the exact two-path allowlist without reserializing product bytes.
- CoCoRaHS retries and deduplicates. After latest-report selection it omits zero
  through 10 observations with unusable station names before the CA/CONUS split;
  11 or more fails closed. Every run logs before/omitted/after counts, threshold
  10, and at most 10 station/report identifiers. This narrow malformed-metadata
  policy does not supply the still-missing overall completeness threshold.
- Delta checks HTTP status, MIME, minimum size, leading PDF magic and terminal
  EOF before Poppler, then strictly validates the complete four-file candidate,
  source/derived values, exact feature identities, dates, units and provenance.
  Optional Gmail states distinguish `UNCONFIGURED`, `RETRIEVAL_UNAVAILABLE`,
  `COMPLETE_VALID_EMPTY`, `MESSAGE_REJECTED`, `TRUST_UNVERIFIED`, `SCAN_INCOMPLETE`
  and `VERIFIED_ELIGIBLE`; the last requires independent approved-sender DKIM
  and valid signed content. Missing configuration is not an empty verified
  mailbox. Gmail logs contain fixed status/counts only, never raw MIME, account
  details, message IDs, credentials, headers or private URLs.
  The product-specific retrieval policy in [PRODUCTS.md](PRODUCTS.md#3-delta-operations)
  bounds transient retries to three attempts. Attempt logs include status,
  normalized MIME, byte count, SHA-256, source/final URL and validation outcome;
  response bodies and raw request exceptions are omitted, URL userinfo/query/
  fragment values are removed and logged values are length-limited.
- GFS validates downloads/JSON and at least one entry, but can retain partial
  target coverage.
- HRRR validates GRIB inventory, grid orientation/dimensions and target
  proximity.
- NBM validates field sets, grid coverage, masks and retained point counts.
- SCAN validates endpoint access, canary retrieval and station coverage.
- Snow checks fresh SNOTEL-SWE and CDEC-SWE observations independently.
  NRCS needs 90% of indexed stations and 90% of expected station-days.
  CDEC needs 92% and 85%, respectively. Required fields, source selection,
  dates, bounds, duplicate checks and stricter overrides still apply.
  When one provider fails, verify the accepted four-file generation and
  retain its exact component. Compare retained row and site counts with
  the component included in both prior summaries. A longer failed query
  adds no days to that history. Apply the fresh provider's full minimum
  plus all retained trace rows at assembly and staged readback. Honor
  explicit combined limits. Refuse replacement if either the predecessor
  or combined set fails validation, or if both providers fail.
- Groundwater validates index, API and output counts, requires every request
  chunk to complete as usable data or a valid empty response, aggregates
  structured request/parser diagnostics, and stages and validates the GeoJSON
  and summary before rollback-capable promotion. Its API and output minimums
  remain 300 sites; candidate-index value fallback cannot satisfy or bypass the
  API gate.
- Streamflow retains its previous GeoJSON and summary when fewer than 100
  distinct indexed sites have latest discharge. The publisher independently
  checks the site identities, values, times, flags and summary counts.
- Major water-supply basin forecasts validate the exact reviewed 51-record
  roster: 18 product-9 identities, 15 major-basin-only product-2 identities and
  18 product-7 April-July identities.
  Checks cover official LID/product identity, unique semantic labels, source
  units and times, ordered product-2 dates, finite/plausible values, cumulative
  nondecrease, source-time monotonicity, per-metric freshness/expiry, null
  sentinels, reconciled family health, deterministic payload ordering and a
  geometry-free schema. Product-7 checks also require unique headline/tabular
  semantics, direct-source fields and a matching 50%-exceedance volume.
  Bootstrap requires all 15 FNF, all three indices, all 14
  expected-available product-2 median series and explicit source-confirmed MHBC1
  product-2 unavailability, plus all 18 product-7 identities while active or
  explicit source-unavailable records out of season. Once a valid prior exists, current-success counts are
  health/alerting signals rather than publication gates: the writer publishes a
  complete degraded 51-record snapshot unless structural or staged validation
  fails.
- The separate CBRFC writer validates exactly three ordered GLDA3/LKSA3
  structural records and separate family health for April-July, water year and
  Lake Mead Local monthly outlooks. April-July
  accepts public values only from official `off*` fields with a valid
  date-precision issue; its point endpoint remains authoritative when the
  secondary list omits a newer valid issue. The server-rendered Lake Powell
  dashboard cross-checks same-issue Apr-Jul volume and percent average at its
  displayed precision; omission, maintenance or lag creates an operational
  notice, while material current disagreement fails validation. Water year
  accepts only direct `Full
  Fcst` and `%Avg` values from the unique semantic `Water Year` row on the
  official situational-awareness page, and never infers percent median. Both
  adapters reject malformed/oversized/error responses, identity/year/unit/type/
  period drift, negative/nonfinite values, backward dates and ambiguous source
  structures. The local adapter requires exact source labels, one LKSA3 identity
  and 12 source months, and never sums them. Its sole reviewed date correction
  changes raw `January 2026` to `2027-01` only for the exact July 1, 2026 issue
  after the official June 1 archive confirms January 2027; the payload preserves
  complete override provenance and an operational notice. Future monthly items
  are popup-only `not_yet_valid`; only the valid current month is map eligible
  while source freshness holds. Bootstrap may establish
  one valid family while others remain explicit failed/unavailable structural
  records; it fails if no active family establishes official data.
- Winter Storm Levels requires one complete NBM cycle with all 41 configured
  horizons (f001 plus f006 through f240 every six hours). It validates exact
  deterministic `SNOWLVL` inventory identity and
  byte ranges, metre units, decoded valid time/CRS, at least 95% finite grid
  coverage, physical range, contour metadata/bounds, stable target structure,
  manifest paths/checksums/sizes, and unique cycle/valid identities. Only
  transport errors and HTTP 408/429/500/502/503/504 receive bounded retries.
  Wrong field/level/unit/time, malformed content, partial horizon coverage, or
  unsafe bundle structure fails and preserves the accepted set. A first seed
  must be one complete current cycle with an active target. Every genuinely
  newer mature publication strictly validates the prior canonical bundle and
  produces exactly two complete cycles; malformed, unsafe, missing,
  checksum-invalid, or uncopyable retained state fails instead of publishing a
  one-cycle degradation.
- NBM QPF requires one complete 40-lead deterministic surface-APCP cycle, f006
  through f240 every six hours, with a lossless WebP and numeric grid per target.
  The R producer and Python validator check source/time identity, complete paired
  targets, decode/dimensions, palette, numeric encoding, bounds and hashes.
  Bootstrap is one explicit complete cycle; steady state retains exactly current
  and previous complete cycles (80 paired targets). The precisely validated
  legacy ten-lead state is only a migration source for a newer complete cycle.

The CoCoRaHS completeness gap remains relevant when interpreting a successful workflow.

## Last-known-good matrix

| Failure point | Current remote behavior | Prior official product |
|---|---|---|
| Upstream retrieval stops the script | No commit step | Remains in Git and Pages |
| Delta optional Gmail retrieval is unavailable, unverified or incomplete | Discard an incomplete scan and invoke the existing bounded PDF route once; copied headers cannot confer trust | Accepted PDF may advance; otherwise preserve the prior complete set |
| Delta has no acceptable whole report, a scientific conflict or invalid/review-only candidate | Fail closed; same/older valid candidates remain no-ops | Prior canonical four-file bytes remain unchanged |
| Delta explicit Gmail canary selects only PDF or produces no validated email candidate | Report held Gmail proof; never enter publisher or shared publication queue | Prior official product remains unchanged |
| Delta receives persistent non-PDF bytes or exhausts retrieval retries | `DELTA_OPS_UPSTREAM_NON_PDF_RESPONSE`, `DELTA_OPS_UPSTREAM_HTTP_RESPONSE` or `DELTA_OPS_UPSTREAM_TRANSPORT_FAILURE` stops preparation before output writes/candidate upload; publication is skipped | Prior canonical Delta four-file product remains unchanged |
| CoCoRaHS has 11 or more retained observations without a usable station name, or its strict candidate validator rejects any feature | Candidate construction/publication stops; diagnostics report the bounded station-name omission evidence | Prior canonical four-file product remains unchanged in Git and Pages |
| One or more CNRFC pages fail after a valid prior exists | Successful families/records advance; failed metrics become unexpired `stale_last_known_good`, `expired`, explicit source `unavailable`, or `failed_no_data` | A complete, honestly degraded 51-record snapshot may replace the prior; values retain their original source and successful-retrieval provenance |
| All CNRFC families fail after a valid prior exists | Complete 51-record degraded snapshot is constructed; family health becomes `outage_using_last_known_good` where provenance values remain, otherwise `unusable` | Prior values may remain as non-map LKG/expired provenance; the prior payload is not left online falsely marked current |
| First CNRFC bootstrap lacks any required 15 FNF, three index, 14 expected-available product-2 median series, MHBC1 source-unavailable confirmation, or 18 valid/seasonally unavailable product-7 identities | No canonical replacement or commit step | No canonical seed is created |
| CNRFC roster/schema/serialization/staged validation fails | No canonical replacement or commit step | Prior canonical bytes remain unchanged |
| One CBRFC family attempt fails after a valid prior exists | Only that family becomes unexpired `stale_last_known_good`, `expired`, explicit source `unavailable`, or `failed_no_data` as evidence permits; independently successful families advance | A complete, honestly degraded three-record snapshot may replace the prior; no family erases another's validated provenance |
| First CBRFC bootstrap establishes at least one valid family, including expired period provenance or the year-round monthly series | The valid family is accepted and the others remain explicit `failed_no_data` or source-unavailable structural records; CNRFC is unaffected | A complete, honestly partial three-record CBRFC seed can be created year-round |
| First CBRFC bootstrap establishes no official family and an active family has an unexplained fetch/parse/validation failure | No CBRFC canonical replacement or commit step; CNRFC is unaffected; the failure is not relabeled out of season | No CBRFC canonical seed is created |
| CBRFC roster/schema/serialization/staged validation fails | No CBRFC canonical replacement or commit step; CNRFC is unaffected | Prior CBRFC canonical bytes remain unchanged |
| Winter Storm Levels source is unavailable, its variable is missing, fetch/decode/validation/publication fails, or any of 41 horizons is missing | Attempt diagnostics preserve the distinct failure class; no manifest promotion or commit step | Prior manifest and referenced contours remain unchanged and age naturally into delayed, stale LKG, then expired states |
| Winter Storm Levels scheduled preflight finds no newer complete cycle | `NO_NEW_CYCLE` or `SOURCE_NOT_READY`; geospatial setup, producer, and publication transaction do not run | Prior manifest and referenced contours remain unchanged; fallback may make one later inventory-only attempt |
| Winter Storm Levels candidate is unchanged except retrieval time | Semantic no-op; no data commit | Prior accepted bytes remain authoritative |
| NBM QPF preflight/candidate/public validation fails, has an incomplete image/numeric pair, or conflicts with the same canonical cycle | No publication transaction or commit | Prior manifest and exact referenced paired assets remain unchanged |
| NBM QPF candidate is SAME or STALE relative to fresh canonical `main` | Shared publisher succeeds as a no-op | Current and previous canonical cycles do not regress |
| Exactly one snow provider fails and valid prior rows exist | Snow publishes a partial-refresh commit containing fresh healthy-provider rows and unchanged prior failed-provider rows, with additive summary status | Failed provider remains last-known-good; healthy provider advances |
| Both snow providers fail, or failed-provider prior rows are invalid/unavailable | No snow commit step | Entire prior snow product remains |
| Transformation error stops the script | No commit step | Remains |
| Implemented QA gate fails | No commit step | Remains |
| Wind QA artifact upload fails | Later default-success commit step is skipped | Remains |
| No artifact files with `if-no-files-found: ignore` | Artifact step succeeds without files | Product may still publish |
| Branch advances before push | Rejected attempt makes no remote update; the shared publisher reconciles once more against fresh `main` | A valid new candidate may advance on retry; same/stale becomes a no-op, while a second race or failure leaves the then-current remote state intact |
| Product commit succeeds, Pages fails | Git has new product; hosted site may remain older | Git and hosted states diverge temporarily |
| Script produces a degraded result that passes its checks | Commit may succeed | Prior product is replaced |
| Local script fails after direct writes | Local checkout may contain partial files; snow and groundwater are product-specific staged-replacement exceptions | Remote remains until a later push |

Last-known-good protection is therefore partial, not universal.

## Atomicity

At the remote Git-ref boundary, a successful push advances all committed product
paths together. A rejected push updates none of them.

The scripts do not universally construct complete product sets in a separate
staging directory and atomically rename them into place. Snow, groundwater, and
Winter Storm Levels are product-specific exceptions: each constructs and
validates its complete prospective output set before promotion. Snow and
groundwater preserve backups and restore already-promoted members if a later
replacement fails. Winter Storm Levels promotes immutable cycle targets first
and atomically renames the validated manifest last; a pre-manifest failure
removes new unreferenced targets and leaves the prior manifest bytes unchanged.
The filesystem still does not provide one atomic multi-path rename. Other local
manual runs can alter final `docs/data` paths before later processing fails.

Delta also validates all four prospective files in temporary storage before
copying to the requested destination. Rejected preparation retains prior bytes;
separate copies are not an atomic multi-path replacement or rollback guarantee.

Safe local reproduction uses:

- a disposable worktree or isolated copy;
- explicit output overrides where the producer supports them;
- review of every changed product path;
- no push or Pages action.

Do not claim local writes are atomic merely because Git publication is.

## Failure investigation

Start with evidence, not dependency upgrades.

Record:

1. Workflow display name and file.
2. Run ID and URL.
3. Trigger, ref, event SHA, preparation HEAD, publisher callback SHA and each
   transaction's fresh-main base SHA, where retained evidence supplies them.
4. Job and first meaningful failing step.
5. Minimal relevant log excerpt.
6. Most recent comparable successful run.
7. Upstream status/schema evidence.
8. Runtime, action or dependency difference.
9. QA artifact status.
10. Git branch/product status.
11. Hosted Pages status.
12. Private BRIM user impact.
13. Cause classification.
14. Minimal proposed fix.
15. Nonproduction verification.
16. Rollback/recovery proof.

Cause classifications:

- upstream unavailable;
- upstream schema/format change;
- authentication/permissions;
- rate limit;
- runtime/dependency;
- action version;
- transformation;
- QA;
- timeout/resource;
- artifact;
- Git publication;
- workflow configuration;
- consumer contract.

Notable incidents and their evidence limits are summarized in
[DEVELOPMENT_HISTORY_AND_RISKS.md](DEVELOPMENT_HISTORY_AND_RISKS.md).

## Incident playbooks

### Upstream outage or timeout

For Delta, an HTTP 200 response can still be a DWR rejection HTML page.
Historical [PR #40](https://github.com/dbo99/brim-live-data-feeds/pull/40) supplied
transport-hardening evidence; its old availability observation is not evidence
of a continuing outage. The current offline fixtures reproduce the rejection
without contacting DWR. Bounded retries improve transient recovery and diagnosis
but cannot restore access during a sustained upstream rejection. The optional
Gmail reader and local OAuth helper are now prepared with independent approved
sender/signing-domain verification; ordinary Gmail ingestion remains disabled.
Copied receiver headers confer no trust. Private evidence exists only through
preparation/metadata creation; the publisher relies on the controlled, exact
hash-bound artifact rather than a caller-supplied authentication label. No
automatic CWC fallback is implemented. See the separately controlled setup,
canary and activation procedure below.
Same-report-date candidates remain publisher no-ops, including manual attempts.

1. Confirm the first failing request and upstream provider.
2. Compare with a successful run and provider status.
3. Confirm no product commit occurred.
4. Inspect official manifest/summary age and Pages availability.
5. Avoid reducing minimums or enabling degraded publication merely to obtain a
   green run.
6. Retry only when provider recovery or the existing retry policy justifies it;
   obtain David's approval for a manual production dispatch or rerun.

### Delta optional Gmail setup and release controls

Ordinary ingestion is disabled until explicitly activated. Source installation,
secret staging, an OAuth browser response and an ordinary disabled workflow run
are not hosted Gmail proof. Repository Actions secrets share the repository's
Actions security boundary; they are not a per-workflow vault. Readonly scope
covers the dedicated mailbox, while sender filtering is an application rule.

The four repository Actions secrets are `DELTA_OPS_GMAIL_CLIENT_ID`,
`DELTA_OPS_GMAIL_CLIENT_SECRET`, `DELTA_OPS_GMAIL_REFRESH_TOKEN` and
`DELTA_OPS_GMAIL_EXPECTED_ACCOUNT`. `DELTA_OPS_GMAIL_ENABLED` and
`DELTA_OPS_GMAIL_EXPECTED_SENDER` remain repository variables. Keep enable `false`
until separately approved. Expected account must match the dedicated mailbox;
expected sender must equal the compiled approved DWR identity. Pass credentials
only to retrieval, never dependency installation, R builders, tests or publishers.
The account uses the secret context in that same reader step, with no variable
fallback. Variables are unmasked by default; masking after the step begins does
not protect its environment preamble. Missing account configuration remains
unavailable, never permission to accept another mailbox. The legacy account
variable remains temporarily for deployed-source compatibility; retire it only
after the corrected workflow is merged and checked, under separate authorization.
Offline wiring tests do not prove hosted log masking. A separately approved
nonpublishing recheck must verify that the account stays out of logs/artifacts.

The workflow has two daily opportunities at 09:30 and 10:30 in
`America/Los_Angeles`, including weekends, using one native timezone entry
through PST/PDT. The cadence also governs default PDF and PDF-fallback attempts;
it does not activate Gmail. The same-date precheck may skip the second
acquisition when today's report is already published. GitHub can delay or drop
scheduled runs, especially during high load; nominal times do not guarantee
on-time retrieval or publication. Do not rely on scheduler delay to catch a
report arriving after a nominal check.
Assess first and additional email arrivals against full subject-day timestamps;
metadata subject labels are not validated science dates, and additional messages
are not proven corrections. An arrival after the final actual check may remain
unavailable until a later authorized run. Same-date prechecks and same/older-report
publication no-ops remain in force; no same-date correction policy is added.

For separately authorized local Desktop setup, use an owner-only directory
`~/.config/brim-live-delta-ops/` (mode 700), with private `client.json`,
`expected-account.txt` and the newly saved `oauth.json` (mode 600). Put only the
intended dedicated account in `expected-account.txt`; do not include its address
in public documentation. The helper does not overwrite an existing output.
Using an already prepared optional Python environment:

```sh
python3 scripts/delta_ops_gmail_oauth.py --authorize \
  --client-file "$HOME/.config/brim-live-delta-ops/client.json" \
  --expected-account-file "$HOME/.config/brim-live-delta-ops/expected-account.txt" \
  --output "$HOME/.config/brim-live-delta-ops/oauth.json"
```

The helper uses exact readonly scope, PKCE, a bounded loopback callback and
issuer/state validation; optional Google callback fields do not weaken those
checks. Safe terminal stages identify failure without echoing callback data or
credentials. Browser callback acceptance alone does not establish token exchange,
account verification or successful exclusive credential save. Do not recreate or
refresh credentials merely to test workflow wiring. Local credentials/raw messages
stay outside repositories, logs and review artifacts.

Operational limits are the [fixed Gmail/DKIM bounds](WORKFLOW_AND_PRODUCT_STANDARDS.md#upstream-retrieval).
PDF recovery invokes the unchanged transport once, with its own maximum three
attempts, 10-second connection/30-second total request limits, five redirects,
and 1/2-second backoffs. Dependency failure can therefore still produce PDF;
PDF-only recovery does not prove Gmail works. No extra outer PDF retry is added.

Release proceeds through separate decisions:

1. Integrate reviewed source and localized documentation, preserving other products;
   obtain consumer acknowledgment of additive provenance/percentage semantics.
2. Approve one hosted nonpublishing test at a specified immutable main commit.
   Supply `gmail_canary=true` and that full commit as `canary_source_sha` to the
   existing workflow, leaving the enable variable false. The event and actual
   checkout must match it before email access. Approve the bounded Gmail/DNS
   traffic, possible PDF fallback and sanitized candidate-artifact disclosure.
3. Review authenticated email selection, heading date, 17/17 coverage, strict
   validation and `publication=NOT_ATTEMPTED`; confirm the publisher was excluded.
   A PDF-only/no-candidate outcome is held proof, even if fallback data is valid.
4. Separately approve routine activation and later verify actual canonical Git
   and public Pages coherence. A source merge or canary artifact does not make
   the product live. A future separately authorized enable change back to false
   restores the ordinary PDF-only route; it does not undo previously published
   data, bypass same-date no-op rules or authorize an official data rollback.

The prepared canary retains the existing 30-minute preparation timeout and
short artifact retention, skips the shared publication queue, and never runs a
real publisher. Review its full [mode and artifact controls](WORKFLOW_AND_PRODUCT_STANDARDS.md#delta-nonpublishing-gmail-test-mode)
before a separately approved dispatch. This procedure grants no current login,
settings change, provider request, hosted execution or publication authority.

### Upstream schema change

1. Retain a minimal sanitized response/schema diff where policy allows.
2. Identify the first missing/changed field and affected transformations.
3. Test parser changes in isolated output or an artifact.
4. Verify empty/partial responses still fail safely.
5. Coordinate private BRIM if serialized output changes.

### Stale product

1. Record the observation cutoff, producer generation, Pages generation and last
   generation accepted by the intended reader. Identify which stage is stale.
2. Check the writer, its manifest or summary, Pages and any applicable watchdog.
3. For a display with several series, inspect the last supported observation
   in each daily or monthly series. Record partial periods and the separate
   reference period. Keep unverified display coverage unknown.
4. Dispatch production only with explicit approval.

### Git push rejection

1. Treat rejection as last-known-good protection.
2. Do not force, pull, merge or rebase generated output in the runner.
3. For any production writer, inspect both bounded attempts and distinguish a
   successful retry, safe no-op, second race or non-race failure.
4. Identify the intervening remote commit and compare the product's current
   semantic state; do not assume every branch advance changes this product.
5. If a fresh product is still needed, seek David's approval for a new manual
   run from the intended latest branch tip. Do not extend the retry loop or
   weaken freshness/completeness checks as an incident workaround.

### Artifact failure

1. Determine whether the artifact is a publication gate or diagnostic only.
2. Confirm official Git paths were not committed.
3. Check path expressions, retention and artifact-action/runtime annotations.
4. Do not change product publication solely to bypass missing QA evidence.

### Permission failure

1. Compare requested workflow permission with the failing operation.
2. Check repository policy/settings read-only.
3. Do not broaden token permissions globally without review.
4. Validate the narrowest change on a nonproduction path.

### Pages failure

1. Compare Git `main` product commit with deployed Pages status/content.
2. Treat source publication and web deployment as separate incident stages.
3. Avoid rewriting correct products merely to retrigger Pages without evidence.
4. Verify consumer URLs after recovery.

## Rollback

The normal rollback unit is an auditable Git commit, not a local file copy.

For a bad official product:

1. Identify the last compatible product commit and all paths in the product
   set.
2. Determine whether the producer schema/code or only generated data is wrong.
3. Confirm private BRIM compatibility with the intended restored product.
4. Prepare a forward or revert commit on a reviewed branch.
5. Obtain explicit approval for official publication.
6. Verify Git `main`, Pages content, manifest/summary and BRIM behavior.

Do not restore one file from a multi-file product while leaving its manifest or
summary inconsistent.

## Backup and recovery model

### Local Git-index recovery

A suspicious local index or lock is not evidence of a remote feed incident or
of a particular actor. Start read-only from the actual worktree root:

```sh
git rev-parse --show-toplevel
git rev-parse --git-dir --git-common-dir --git-path index
git rev-parse HEAD
git status --short --branch
git diff --name-only
git diff --cached --name-only
git ls-files --others --exclude-standard
```

Check whether `GIT_INDEX_FILE`, `GIT_DIR` or `GIT_WORK_TREE` overrides are set
without dumping the environment. In a linked worktree, `.git` is normally a
pointer file and the index belongs to that worktree's Git directory; never assume
the canonical checkout's index is the repair target.

Before an approved repair, preserve the index/lock evidence, available staged and
unstaged patches, and independent copies of affected tracked/untracked files
outside the public repository. If a Git read fails, retain its sanitized error
and preserve files directly. A lock may belong to an active Git process: establish
ownership before any removal. Do not reset, clean, rebuild an index or switch
branches merely to make status clean. Agree on the exact repair with David after
preservation, then reconcile saved work against the intended current base file by
file, verify staged intent and unrelated files, and review the resulting diff.
Local repair does not authorize a push, rollback or production dispatch.

### Backup coverage

| Asset | What protects it now | Limitation |
|---|---|---|
| Workflow/script history | Git/GitHub history | No independent archive documented |
| Tracked products/manifests | Git history and current Pages source | High-frequency history grows; Pages is not a backup service |
| Hosted last-known-good | Last successful Pages deployment | Deployment retention/restore is not a contract |
| Actions logs/artifacts | GitHub retention | Temporary; retention varies by workflow |
| Static/manual context | Git plus external preparation workspace | Refresh provenance is split |
| Integration/recovery ASOS RTW020 material | Separate recovery material | Not canonical Git history; vulnerable to drift |
| Private BRIM compatibility | Separate private Git history | Does not archive public product payloads |

Recommended independent baseline contents:

- repository bundle or mirror;
- current product/manifests with SHA-256 checksums;
- workflow/product commit map;
- static-context provenance;
- private BRIM compatibility note;
- restore instructions and a dated validation record.

Any future synchronization of an integration copy must first preserve
integration-only files in a dated recovery bundle with hashes. The unreviewed
RTW020 ASOS producer is the current known example.

## Recovery verification

A recovery is complete only when:

- repository and product commits are identified;
- every file in the product set parses;
- manifest relative paths resolve;
- counts/sizes are plausible but not treated as sole QA;
- timestamps have their documented meaning;
- Pages serves the intended bytes;
- private BRIM loads the product and handles stale/missing behavior;
- no unrelated product or source path changed;
- the recovery action is auditable.

## Incident report

Use this compact final structure:

```text
Incident:
Workflow/run/ref:
First meaningful failure:
Classification:
Upstream evidence:
Artifact status:
Git product status:
Pages status:
BRIM impact:
Last-known-good proof:
Minimal fix:
Nonproduction validation:
Rollback/recovery:
Remaining uncertainty:
```

### Provider restrictions and incomplete responses

Enforce a known provider directive for its authenticated scope and duration.
Missing response headers leave the directive unknown. Preserve that uncertainty
and the charged attempts and bytes. Never infer an expiry or unused allowance.
Where a feed supports an owner disposition, authenticate the exact terminal
evidence and enforce current restrictions before admitting a later eligible day.
An unreconciled charge holds acquisition. A fully reconciled failure still
consumes its original day. Scientific rejection retains the last-good product.

A ready artifact requests CDEC ownership. It does not prove a provider transfer.
`Competing CDEC claim on same parent` means the controller read a different
run's owned child of the requested parent. `CDEC claim unconfirmed` means
the readback did not establish that race or the requested claim. In either
case keep the collector stopped. Check the protected lineage, both jobs and
any spending receipts before attributing traffic. Never repeat the write or
clear a competing owner's restriction on the strength of either diagnostic.

For a refused SWE demand, keep the slot and physical-day debit. Only a
complete NRCS-only HTTP 200 ledger, skipped terminal and failed build with
no publisher work can take this path. Authenticate the sole ordinary ready
signal against its job and build, using the original job's uploader record
if the short-lived signal has disappeared. Verify the protected predecessor
and either its unchanged tip or a complete linear comparison showing a
different run claimed the direct child. A null ticket or a later clear by
itself is insufficient. Missing or contradictory evidence stops admission.
This check accounts for a failure. It grants no transfer or publication.
Current ownership, directives and continuation rules apply separately.

When the SWE supervisor verifies an active CDEC backoff, it can exclude CDEC
for the entire attempt. The isolated builder can use validated NRCS observations
and the existing provider-specific carry-forward rule. Inspect each provider's
fetch status, QA and publication action alongside the dates of the included
observations. A later failed attempt leaves historical gaps and source clocks
intact. The supervisor refuses CDEC transfers for the whole attempt, even
if the hold expires. An ambiguous owner, unverified restriction or
unreconciled preceding spend still holds admission.

When CDEC is interrupted after independently valid NRCS observations, the
supervisor seals its metered transfers and the four candidate hashes. A trusted
preparation step identifies that receipt before the existing controller records
it on the exact owned ticket. The protected child retains the bounded normalized
ledger, original attempt and artifact identity, including measured and reserved
bytes. Both the preparation and publisher verify controller attestation and
candidate hashes. The shared publisher reconciles the carried CDEC rows against
fresh main. A missing confirmation blocks publication and the original day stays
charged. Later eligible NRCS preparation checks the producer and controller
job records against durable accounting. The deployed default continues to
require separate exact-ticket reconciliation.

**SWE receive continuation when enabled.** Only a
successful first-attempt partial SWE delivery from a verified clear origin
can qualify. Authenticate the terminal producer, publisher and controller,
direct child, complete charge, ordered successful HTTP 200 transfers and
one final unknown CDEC receive error. Require the original build log to
show zero captured headers, status zero and the matching adjacent debit.
A generic ledger error, absent diagnostic, conflicting status, known
restriction or uncertain ownership cannot grant a transfer.

The next otherwise admitted SWE slot must have an intended Pacific day
later than both the failed slot day and the last civil day charged.
The optional `swe_receive` field of `CDEC_LIVE_CONTROL` joins the version
`swe-recv-next-day-v1`, lowercase SHA-256 of the exact source-bound SWE
clearance and either `standing` or an exclusive Unix-seconds deadline
with slashes. Omit the field to keep the default. To change or revoke
the rule, first disable SWE and drain its outstanding work and paired
controllers. Reconcile reserved transfers before replacing or removing
the field and restoring valid routes. Variables are queue snapshots.
Editing a variable alone cannot revoke an in-flight job.

The supervisor binds its existing demand to the rule and parent. The
controller rechecks live enablement, ordinary build admission, demand
age, restrictions and the exact tip before a non-force claim. Only
authenticated ownership permits transfer. Preserve UNKNOWN and all
charges in history. An unseen provider directive could still conflict
with a later request. No known restriction can be waived. A crash or
another interruption before verified release requires reconciliation.
Reservoirs cannot use this rule. Neither schedules nor budgets change.

For SWE, a successful start-step skip is administrative. The summary records
the trigger, Pacific slot, query cutoff, clocks and reason. An authenticated
pre-start, spent, already delivered, deferred or too-late arrival does no
acquisition or publication and cannot advance freshness. A missed slot stays
missed. Later admission checks the skipped build and publisher and requires
empty artifact evidence. Prior charges and restrictions remain in force.
Use publication readback and each provider's included date and action to
distinguish refreshed SNOTEL-SWE or CDEC-SWE from carried-forward data.

### SWE source settlement

Disable SWE only. Drain producers and their paired controllers without
cancelling work. Reconcile every charge, the last terminal run, four-file
generation and protected CDEC state under the incumbent clearance before
switching source. Check both soil peers' reviewed workflow identities.
The normal `review-checkpoint` path starts on a later Pacific day and uses
`slots-v1/<first-date>/<reviewed-source>/<generation>/after-<run-id>` in
`SWE_PROVIDER_CLEARANCE`.

For an approved transition on the terminal run's Pacific completion date,
use `review-checkpoint --same-day` while fenced. Append the returned
`/zero-v1-<sha256>` field immediately after the run ID, before any existing
decision suffix. This binds the date, generation and consecutive native
run, source, job and build evidence through the settled run. The gate
rechecks the prefix at that anchor, including events behind a future-start
clearance. It reads back to a slot whose release plus the maximum build
interval is no later than local midnight. A reservation touching that day
rules out this option even with zero bytes, no publication or a previous
evening's slot. Missing, conflicting or exhausted history cannot prove zero.
The ordinary later-day route still requires its own full settlement.

Recheck the fence, current history, source, generation and provider controls
before installing. A changed boundary invalidates the proposal. While
fenced, verify the integrated source, rebind the standing receive digest
when enabled, install the matching clearance last and verify both values
before restoring prior routes. Keep original receipts. Later runs spend
normally across all routes. A verified older delivery rolls the history
forward as usual. This option neither reopens a spent slot nor advances
the separate later-day CDEC receive rule.

<a id="scan-finite-hosted-commissioning-and-inactive-private-mode"></a>

### SCAN manual commissioning and scheduled operation

#### Routine SCAN operation

The independently revocable standing policy serves scheduled and manual refreshes. It uses `scan-standing-3` in
`SCAN_DAILY_PILOT_JSON` and matching `SCAN_NRCS_CLEARANCE` with value
`schedule/standing/<policy-sha256>`. The owner approves the merged source,
all 23 pins including the Pages helper, exact predecessor run, source
and five-file publication, first Pacific operating date and unchanged budgets.
Activation requires separate standing shared-NRCS coordination. Install the
policy first and the matching clearance last. The manual variable may stay
absent. Source review and merge alone confer no operating authority.

Standing admission records the complete resolved-runtime fingerprint for each
reservation. A new standing policy may omit `runtime_signature` and use the
source-pinned R and core package versions, reviewed core archive hashes, official
dependency lock and that run's Linux qualification. Existing policies that
specify a fingerprint continue to require an exact match.

A runtime refusal inside the reservation step can precede spending. The guard
authenticates the terminal job graph and the original control archive, including
the initial admission, classified pre-reservation refusal, skipped acquisition
and absence of reservation/account files. During a source transition, optional
`prior_admission` binds the prior reviewed source and policy digest for this
check. Keep `prior_standing` bound to the published generation. Missing or
inconsistent evidence holds admission. Remove the prior admission binding
once a verified successor places the event behind the rolling product anchor.

A prior standing duplicate can originate from either trigger. Retain its
single original control ZIP. It must contain only the initial
`ALREADY_DELIVERED` receipt for the old policy, generation, cutoff and
run. Verify that the job skipped reservation through candidate upload
and skipped publication. Failed accounting still blocks settlement.

The 14:30 and 19:43 UTC triggers share the non-cancelling NRCS preparation
queue with SNOTEL SMS and SWE. For an ordinary manual refresh on main, leave
the cutoff empty and `acquire_only` false. All three opportunities share one
daily allowance. Only standing mode admits the second scheduled trigger.
GitHub creation determines the Pacific budget day and its preceding completed
source date. Initial admission authenticates standing authority, source, the
published generation and intervening history. If that cutoff is already
delivered, the event skips setup, reservation, acquisition and publication,
even before the first acquisition day or after the acquisition window closes.
The event keeps its original eligible Pacific day across a queue delay.
Release is due by 14:30 UTC the following day, except that September 30
closes at Pacific midnight for the water-year change. Acquisition closes
45 minutes before release. Initial admission needs more than 130 minutes
until release. Reservation needs more than 70 minutes until release and
more than 20 minutes 30 seconds until acquisition closes. The 20-minute
publisher allows eight minutes for full-history checkout. Before starting
the shared transaction, require the original predecessor, more than 30
minutes until release and at least ten minutes left in the publisher job.
Use its authenticated start time, including setup and candidate download.
Missed triggers create no spend. A subsequent successful
full-WY acquisition may supply genuine observations for earlier gaps.

Preparation retains full history with an eight-minute checkout bound.
Finalization and control upload require successful checkout. An earlier
failed checkout can be recognized without a control archive only with its
trusted execution closure, complete first-attempt job and step graph,
skipped admission, reservation, collection and publication, and confirmed
empty artifact inventory. For an earlier reviewed graph that also attempted
finalization, authenticate the matching `prior_admission` closure separately
from the last delivered generation. Never extend this rule to missing
accounting after checkout.

A manual private-custody refusal leaves the daily allowance available only
when its trusted workflow and first-attempt jobs prove that preparation and
publication were skipped, the refusal step alone failed, and the complete
artifact inventory is empty. A partial job graph or unexplained artifact
blocks successor admission.

At admission and before reservation, reconcile a contiguous sequence from
the latest authenticated publication to the current run on GitHub's latest
100-run page. Check trusted preparation and publication job graphs, candidate
account validation, both published cutoff summaries and the first-parent
product history. A standing publication identifies its run and attempt, policy
digest, prior product commit and a digest of the five candidate file hashes.
The publisher checks the predecessor under the shared publication lock.
Unrelated publications can advance main. A pre-reservation failure requires
the trusted skipped spending path and original control-artifact receipt.
A validated upload followed by publisher checkout or download failure also
consumes the original Pacific day. Verify the successful preparation graph,
skipped write and certification steps, original control archive and complete
request accounting. Keep the published predecessor. The two-day candidate
payload may expire independently. If the write step ran, reconcile the
actual main history before drawing a conclusion about publication.

A fully accounted failed acquisition remains charged to its original Pacific day.
For a complete initial GET 504 or a complete plan with a successful GET and
canary followed by station 5xx responses among otherwise successful requests,
the finalizer can confirm spending even though the build failed. Validation,
candidate upload and publication remain skipped. The predecessor stays in place.

Before a later acquisition the guard verifies the original source and policy,
terminal steps, single control archive, approvals, runtime, reservation and
every ordered receipt. An earlier failed accounting step with the matching
station-status rejection requires the same independent recount. The prior
binding `prior_standing` names only the actual generation, producing
source and policy, including any original retry opt-in. Keep the original
failure and full charge.

When intervening executions used different grants, bind the complete
post-generation prefix with `prior_executions_v1`. Each consecutive range
ends at inclusive run number `through` and binds its own `reviewed_source`,
`policy_sha256`, optional original `station_503_retry` and `event_sha256`.
Use the guard's `execution_seal` over the authenticated generation, range
and original ordered run identities, including actors and creation times.
Check ancestry, executable closure, jobs and original controls independently.
A spent-day refusal from either trigger requires the prior debit and
matching no-work files. This includes an earlier guard's
`PRIOR_SPEND_OR_UNKNOWN` only for a sealed initial refusal on an
independently accounted day with reservation and collection skipped. `prior_admission` cannot authorize spending.
Old policies without ranges retain their original checks. Close only the
necessary ranges at upgrade. The 16,384-byte policy limit, latest 100 runs
(including anchor and current event) and original evidence availability
still bound recovery. Hold on any gap or exhausted limit. A verified newer
publication rolls the anchor forward and retires the earlier ranges from
replay. Omit them on the next rebind.

Only an explicit standing `station_503_retry` value of `after-grid-v1`
permits one identical non-canary station POST after the complete grid for
a single fully measured, directive-free HTTP 503. Retain the original
charge. Require complete headers and remaining attempt, body and time
headroom. This can raise 29 or 57 physical requests to 30 or 58 within
the same campaign ceilings. Never repeat the endpoint or start a second
campaign. Only a complete validated five-file candidate may publish.
A measured response cannot waive a provider stop. The verified transport
latches directives including Retry-After even on complete responses. Fatal
or ambiguous evidence blocks admission, as does any current provider hold.
Incomplete history or missing required evidence holds acquisition. No
automatic spending retry follows. Older generations remain in main history.

An unresolved initial GET blocks later acquisition by default. After separate
owner approval of the risk of an unseen directive and unknown consumption,
one sealed historical range may include one `accept_unknown_get_v1` binding
with `run_id`, preparation `job_id`, `artifact_id` and `artifact_sha256`.
Include the binding in the execution seal. Verify the failed build and
finalizer, skipped publication and original seven control records. Only a
single UNKNOWN initial GET with null status, zero recorded bytes, the
original full limits and a fatal marker qualifies. Older records lack a
reason. A classified failure must show `BACKEND_EXCEPTION`. Neither case
establishes a timeout, actual consumption or the absence of a directive.

Keep the whole reservation charged to its Pacific day. Authenticate any
subsequent sealed `UNKNOWN_FAILED_RECEIPT` initial refusals against that
debit and their original no-work files. Only a later ordinary day can
proceed under current authority and provider checks. A new UNKNOWN or a
known restriction still blocks acquisition. Retire the binding with its
range after verified successor publication.

Withdraw standing operation by disabling this SCAN workflow first. The guard
reads its live enabled state during admission, immediately before reservation
and before publication. Remove the clearance, reconcile and drain any admitted
run, then retire the policy. Disabling cannot undo requests already started.
Keep the workflow disabled while queued jobs still carry a withdrawn policy.
A provider hold follows the same procedure for in-flight exclusion. Each feed
keeps its own authority. An unrecognized peer workflow or unresolved active
preparation holds SCAN. At release, verify that each enrolled peer places its
read-only provider job under the shared non-cancelling NRCS lock. At runtime
the guard authenticates its identity and compares its workflow with the reviewed
release. A change to a one-line step display name preserves enrollment. Changes
to executable steps, jobs or locks require review. A matching queued peer may
wait while the current job runs. Confirm native run accounting, the committed five-file set and
independent Pages bytes on the first standing delivery.

#### Separate restoration controls and acquisition limits

The manual boolean `acquire_only` defaults false to preserve existing writer
semantics. True is currently **held before preparation** because no approved,
durable private candidate/receipt delivery route is configured. A separate
minimal job fails with a fixed non-sensitive message; it has no checkout, grant
environment, collector or upload. The preparation job is excluded at job level,
so its environment, collector output and failure diagnostics cannot become
public logs in acquire-only mode. Both candidate and `always()` control-receipt
uploads also explicitly exclude that mode. The publisher remains excluded.

Normal manual false and scheduled publication retain the five-file candidate
artifact and separate write-capable publisher. Preparation has contents/read
and actions/read, the latter only for authenticated run-history checks. These
are publicly readable Actions surfaces, not private custody. The historical
`scan-c13r-finite-1` pilot required explicit false `acquire_only` and refused
missing, string-valued or mismatched modes. Old grants do not authorize this
route. A valid grant cannot release the private-mode custody hold.

No public summary, candidate hash, ephemeral runner directory or skipped
publisher proves recoverable private evidence. A future private commissioning
route needs separately approved durable custody and authenticated recovery;
otherwise an explicitly reviewed public-disclosure scope or attended local
private route is a separate decision. This safeguard neither installs such a
route nor authorizes acquisition, workflow activation or disclosure.

Preparation uses Ubuntu 24.04, the existing R 4.6.1 action and the bounded
provisioning mode of the existing SMS qualification runner. Its lock selects
soilDB 2.9.2, httr 1.4.9 and curl 8.1.0; the exact runtime check remains mandatory.
Dependency body hashes and selected transitive versions are recorded per setup.
The finite commissioning policy binds its scheduled cycles to the manual
runtime signature, including reused platform versions. Missing or changed
dependencies refuse before acquisition. The actual Linux process must pass
contained SCAN formatter/transport/timeout tests with non-loopback egress denied
before production admission. Preliminary Mac tests do not establish that pass.

**Separate finite restoration procedure.** The manual `SCAN_LIVE_APPROVAL_JSON` binds the exact merged source SHA, future
run number, first attempt, current UTC acquisition/release windows and complete
code hashes/budgets. `SCAN_PROVIDER_HOLD` must explicitly be `false`; it is a
local operational hold switch, not worldwide provider clearance. Obtain fresh
shared-NRCS coordination and report unknown incident/backoff coverage honestly.
The first metered endpoint/canary checks remain part of the same campaign.
`Retry-After`, refusal, malformed/unknown transport or exhausted budgets stop it.
The cutoff must be the preceding Pacific calendar date; the builder retains
only eligible current-WY dates through that bound without filling missing days.
No new observation or reference acceptance is implied by a cutoff.

The November manual and seven November 13–19 slots used the expired
`scan-c13r-finite-1` schema. Its acquisition entry points have been retired. The original decisions,
receipts and historical calendar checks remain available for recovery.
The renewable `scan-finite-2` schema uses the same two owner variables and
requires explicit approval, the exact code/input hashes and the existing budgets.

For manual publication, bind one future run number, the last reviewed run from
an earlier Pacific date, the preceding-day cutoff and a window of at most four
hours on one Pacific date. Bind the exact main event SHA directly, or bind the
public PR number and reviewed head SHA before merge. The latter requires the
actual main event to equal GitHub's recorded merge SHA and the reviewed head to
be the second parent of that merge. The guard checks the public PR over GitHub
HTTPS, without a PR permission on the job token. A later main commit requires
a fresh manual decision. Initial admission must still leave more than 125
minutes for the complete run.

Provider-denied hosted QA5 exercised the direct `source_sha` path with historical
run evidence. The earlier PR lookup returned HTTP 403 in the reconstructed QA
case. Neither result establishes the original exception in run 164. Retain both
receipts and verify the actual source and run history for live admission.

For a finite daily campaign, approve one to seven consecutive Pacific operating dates
in `SCAN_DAILY_PILOT_JSON`. The existing 14:30 UTC cron opens each slot.
The policy specifies a window of 150–840 minutes plus 15 minutes for release
and expires at the final release boundary. A late arrival after UTC midnight
still belongs to the original Pacific date. The initial and pre-acquisition
fit checks govern the effective latest launch. October 1 refuses because the
preceding day belongs to the prior WY under the existing builder contract.
January 1 can retain data through December 31. From January 2 through
September 30 the current-WY query needs two calendar years per station,
with 57 physical requests. The reservation binds one endpoint GET followed by
28 or 56 station-year POSTs. The newest-year canary runs first and is removed
from the remaining grid. The meter checks each request against the plan before
dispatch. The wrapper and candidate audit require a complete matching account
within the existing campaign limits.

The first finite daily slot follows a successful manual run on the previous Pacific
date. Renewal follows the successful final scheduled slot of the previous
period and retains the successful manual source and resolved runtime signature.
The guard checks the complete bounded history (up to 100 rows), consecutive
run numbers and one successful predecessor per approved date. Missing or
duplicate slots, failed attempts and unresolved spending stop continuation.
A new manual grant can reconcile one earlier out-of-campaign cron on the same
day when the complete authenticated job record proves either checkout failed
before admission, or checkout succeeded and initial admission failed. Both cases
require skipped reservation, acquisition, validation, candidate upload and
publication. Only the expected finalizer, receipt retention and runner cleanup
may follow the early failure. This evidence can
also explain an unused cron on the manual anchor date before daily service
starts. It cannot excuse a failed approved daily slot. Public data-only
commits may advance during daily service while the commissioned code and
roster still match. The existing SCAN preparation and shared publication
queues retain their separate concurrency limits. Shared NRCS clearance is
still required.

#### Exceptional finite restoration and historical evidence

A separately approved manual restoration may name a failed manual predecessor
in the existing finite policy. The existing `predecessor_run_id` identifies
the run. The optional `manual_recovery` object binds its `run_number` and
`source_sha`, the ordered `out_of_campaign_run_ids` and the installed
`daily_policy_sha256`. The usual manual predecessor succeeded at checkout
and failed initial admission on its first main attempt. Manual run 167/1 also
qualifies when its reviewed source, complete job graph and sole retained control
artifact match the verified record. Admission and R setup succeeded, bounded
provisioning failed, and every reservation, acquisition and candidate step was
skipped. The authenticated artifact digest binds the successful admission and
final NOT_RUN receipts. Missing, expired, additional or different artifacts
refuse recovery. Verify the trusted
workflow, admission guard and always-run finalizer, and the complete skipped
spending and publication steps. Every intervening run number must be present.
Only individually reviewed, out-of-campaign cron failures with complete
no-spend evidence may intervene. Before approval, independently verify the
effective daily policy on each named cron and its digest against the proposed
binding. The runner checks the installed digest, excludes dates in that
calendar and refuses missing, duplicate or unlisted evidence. Recovery reads
at most 100 runs over a bounded date range and confers no daily authority.

Unexpected admission errors produce fixed stage and category labels in the
control receipt and job log. GitHub reads distinguish run detail, run history,
prior jobs and the public PR, including the HTTP status when available.
Exception text, headers, response bodies and policy bytes are excluded from
these diagnostics. A failed initial receipt still requires independent job
evidence before concluding that no spending occurred.

Each campaign reserves before launch and retains sanitized accounting. Bounds
are 87 physical attempts, 20 seconds native and 1,200 seconds acquisition. Source
retries are disabled; the expected complete run is one GET plus 28 POSTs,
including a reused successful canary. Internal decoded-body caps are one byte
below 2 MiB/174 MiB to include the existing transport's possible EOF-probe byte
inside those approved ceilings. Incomplete accounts cannot publish.
Raw child/provider logs stay off public logs/artifacts. Candidate upload requires
exactly the five products plus publisher metadata; control uploads use explicit
safe paths. No private acquisition evidence is imported.

The SCAN wrapper records fixed outcomes `BUILDER_EXCEPTION`,
`ACCOUNT_REJECTED`, `RUNTIME_RECEIPT_FAILURE`, or `BUILT_ACCOUNT_COMPLETE`.
Deadline subtraction can round an advertised request duration above its explicit
limit. The meter conservatively clips that duration to the requested and configured
limits while retaining both absolute deadlines; the strict 20-second predicate is
not relaxed. A fixed `account_refusal` code identifies the first failed clause on
the original in-memory operands, before JSON serialization. JSON numbers do not
preserve proof of original R types, attributes or floating-point bits. Only enumerated phases,
allowlisted exception categories and projected numeric/enum accounting fields
are public. Raw messages, arbitrary error classes and child output are not.
Builder return and account acceptance remain separate facts, neither of which
proves a valid product. The unchanged five-file validator runs separately with
its output captured locally. Metadata preparation keeps the canonical CLI
allowlist order and runs with captured output as well.

An independent `always()` finalizer records `failure-summary.json` from bounded
receipts and actual step outcomes, without reading raw logs. It distinguishes
`VALIDATION_FAILURE` and `SUPERVISOR_FAILURE`; missing or inconsistent evidence
cannot become `VALIDATED_CANDIDATE`. A filesystem failure can prevent a receipt
write, and runner loss can prevent even the finalizer from executing. Such
absence remains unverified, not successful. Only this exact additional safe
JSON path is uploaded; local bounded directories and raw logs remain excluded.
The fixed outcomes `ACCOUNTED_ENDPOINT_504` and `ACCOUNTED_STATION_HTTP_FAILURE`
confirm the debit only. The original R refusal remains in the summary.
The finalizer cannot clear a failed step or authorize publication. Private
acquire-only mode remains excluded from preparation and all these uploads.

The earlier post-transport incident's `FAILED_OR_UNKNOWN` receipt does not
identify the original builder/accounting cause. Evaluating a serialized account
does not reconstruct its original in-memory precision or recover lost logs.
Adding diagnostics does not release the provider hold or authorize another run.

Initial fit reserves 60 minutes for setup/provisioning/qualification, 20 for
acquisition, 15 for publication and 30 for queue/delivery/closure. Fit is checked
again before acquisition and publication; bounds are not runtime predictions.
Preparation is capped at 90 minutes and publication at 15. Existing sampled
memory supervision retains its 3 GiB trigger/4 GiB ceiling. Child files have a
256 MiB limit, logs a 16 MiB sampled trigger, and runner scratch an 8 GiB sampled
allocated-byte trigger with at least 12 GiB disk headroom before work. Sampling
does not prove an instantaneous aggregate disk or memory cap. Explicit package
downloads retain their shared 4 GiB body bound; platform-managed setup is
separately covered by step/job limits and headroom, not those body counters.

The C13 pilot expired on November 20, 2026 at 08:00 UTC. Retain its policy and
receipts for replay. Ordinary manual and scheduled admission share standing authority. A separately
approved finite restoration uses its own policy and history checks. An enabled
registration or passing QA job grants no spending authority.

## Historical retained releases

These three finite identities are spent. Keep the staging objects, run records,
validated public bytes and recovery procedures. A new operation requires its
own supported route and authority.

### Finite retained SNOTEL R11 publication

The R11 bridge delivered its single two-file snapshot at `e406569d61c1`. The
original product, staging identities and reviewed replay source remain in history.
The standing workflow owns subsequent acquisitions.

### Finite retained SCAN snapshot publication

The C11 bridge published the five-file snapshot at `521b1c0cbf56`. Its first
run remains spent. Original inputs, release source and published bytes remain
in history. The standing SCAN workflow owns subsequent acquisitions.

### Finite retained CDFW dated-point release

`publish-dendra-retained-cdfw.yml` completed its only authorized manual run and
attempt at publication `bef34b323a27`, using the pinned public data-only staging
commit. Its November 24, 2026 deadline was 20:10 UTC, with 25 minutes
reserved at admission. Preparation
reads staging objects as data, checks the absent destination and validates the
17 approved JSON files. Only the write job enters `brim-live-main-publish`.
The shared publisher repeats the Dendra validation against fresh main and the
staged result. Unexpected prior content stops publication. An identical complete
generation found during reconciliation is an unchanged result. Verify Pages
and ordinary file-origin HTTPS access separately after Git publication.
