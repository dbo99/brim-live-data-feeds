# Workflow Agent Instructions

These instructions apply to `.github/workflows/`. Root `AGENTS.md` also applies.
Workflow changes are production-control changes because they determine what can
write public feed paths.

## Before editing

Read:

- `docs/PRODUCTS.md` for the affected workflow's exact trigger, builder, outputs,
  format, and current gaps.
- `docs/PUBLISHING_AND_OPERATIONS.md` for dispatch and publication behavior.
- `docs/WORKFLOW_AND_PRODUCT_STANDARDS.md` for current versus recommended workflow
  controls.
- `docs/BRIM_CONSUMER_CONTRACT.md` if any public file, manifest, field, unit, time,
  or fallback behavior may change.

Trace the proposed edit to its actual callers. For a shared publisher, runtime
or permission change, check the common invariant across affected jobs. For a
product-local change, check that feed and the interfaces it calls. Reuse accepted
evidence for unaffected paths.

## Workflow classes

Production writers have scheduled/manual triggers and Git publication authority.
The HRRR sandbox and groundwater preview are read-only, artifact-only support
workflows. The wind watchdog reads wind manifests/state and can dispatch
ASOS/AWOS, GFS, HRRR, and NBM writers on the selected ref; it does not itself
commit or publish repository data.

Do not give support workflows production writer permissions or publication steps
without an explicit design change.

## Production writer invariants

Preserve or deliberately improve all of these:

- Explicit least privilege: `contents: read` for `prepare-candidate` and
  `contents: write` only for `publish-to-main`.
- Checkout of the selected reference.
- A run-local isolated candidate artifact between preparation and publication.
- No top-level production-writer concurrency block, so preparation jobs may run
  concurrently.
- The constant job-scoped `brim-live-main-publish` concurrency group on
  `publish-to-main`.
- `cancel-in-progress: false` so another product writer cannot be cancelled midway
  through publication.
- `queue: max` so pending publication jobs are retained.
- Bounded job timeout with margin for validation and Git publication.
- One documented builder entry point.
- An exact output-path allowlist matching `docs/PRODUCTS.md`.
- Product-specific validation before Git staging/commit.
- No-op success when accepted outputs are unchanged.
- Product-specific generated-data commit message and normal non-force push to
  `main` from the authorized publisher job.
- No broad staging of `docs/`, the repository root, or unrelated products.

The trusted `control` job in `cdec-live-control.yml` may advance
`refs/heads/ops/cdec-backoff` for separately authorized main-branch SWE and
reservoir runs. It authenticates the source, owner, parent and receipt.
For a failed CDEC component of an otherwise valid SWE candidate, this controller
may append the nonpermissive accounting child. The publisher verifies that
child and the bound four-file candidate before its ordinary reconciliation.
For an authenticated failed SWE acquisition, the same job may append its
nonpermissive accounting receipt and accept an explicitly authorized main-branch
manual dispatch to reconcile the exact ticket and CDEC restriction while
the SWE workflow is disabled and its spending clearance is absent. The manual
route ends after the protected child readback. Only that job writes control
state. Both collectors have read-only repository access and their provider
subprocesses receive no GitHub credentials. An
interrupted owner requires reconciliation before further covered transfers.

Soil and SWE manual and scheduled triggers share the same per-feed daily allowance.
Verify enrolled peer preparation locks after workflow changes. Keep historical
control verification separate from authority to write a new control record.

All product writers publish to the shared `main` branch through the bounded publisher.
Changing the publication concurrency group is a cross-product safety change. A
manual feature-branch run may prepare an ordinary-shaped candidate in isolated
runner storage, but its publisher job cannot update `main`; official Pages
continues to serve `main/docs`.

## Triggers and permissions

Retain the current schedule/manual shape unless the task explicitly changes it.
Use the declared timezone and measured event and runner delays when evaluating a
schedule. Allow time for upstream availability, acquisition, validation, queueing
and delivery. For finite acquisitions, check the approved provider limits, holds
and release deadline before spending. Scope a required provider exclusion to
jobs that contend for that provider. Keep the shared main-publication queue on `publish-to-main`.

There are no pull-request triggers in the current workflow set. Do not expose
write permissions or repository secrets to untrusted pull-request code. Prefer a
separate read-only validation workflow if pull-request execution becomes a
requirement.

The wind watchdog's `actions: write` scope exists for dispatching ASOS/AWOS,
GFS, HRRR, and NBM writers on the selected ref. Sandbox and preview jobs should
remain `contents: read`.

## Dependencies and actions

Review publisher, version/runtime support, inputs, permissions, and data exposure
for every action update. Apply a shared runtime repair to its affected callers.
Preserve artifact identity and retention unless they are in scope. Keep system
and R dependencies aligned with the builder. Current versions
and product-specific tools are documented in the workflow standards.

## Retrieval and secrets

Pass secrets only to the step that needs them. The groundwater workflow may inject
`API_USGS_PAT`; never print, serialize, upload, or echo its value. Keep debug logs
and artifacts free of request headers and environment dumps.

Bound network operations with the job timeout and builder-level retries/timeouts.
More retries are not always safer: leave time for validation and publication.

## Publication block review

For changes to Git commands, verify:

1. Preparation records the selected source SHA, publication is authorized only
   for `main`, and the commit and push target are `main`.
2. The path list includes every intended output and nothing else.
3. A rejected/failed builder cannot create an accepted commit.
4. An unchanged build exits without an empty commit.
5. Concurrent `publish-to-main` jobs serialize through
   `brim-live-main-publish` rather than force-push over each other.
6. A push conflict receives only the bounded fresh-main reconciliation retry,
   then fails visibly and preserves remote state.
7. Generated files are coherent before staging.

Do not add automatic force, destructive reset, or branch fallback behavior.

## Validation

Parse changed YAML and inspect rendered triggers. Verify permissions, concurrency,
timeout, checkout ref, action versions, builder command, artifact behavior,
staged paths, commit message, and push target. Verify concurrency on the publish
job and check the preparation job's read-only permissions independently. Compare
owned paths with the catalog and check the diff for unintended schedule,
permission or secret changes. Use saved or isolated evidence where appropriate.

For incidents, retain the ref/SHA, first failing step, relevant sanitized log,
artifact state, product/Pages state, comparable success, and last-known-good
proof. Route the full investigation through the operations guide.

Do not dispatch a production workflow without explicit maintainer authorization.
Report any behavior that could not be tested and the remaining publication risk.
