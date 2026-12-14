# Optional production trigger

This scheduled-only Worker supplies a starting signal. Native cron remains registered.
No HTTP endpoint, mutable Worker ledger, package installation or provider access is required.
The checked-in Wrangler configuration has no cron, no enrollment and a default of
`off`. An inactive deployment cannot establish freshness.

## Operation

Treat `wrangler.json` as the sole deployment configuration. One UTC
`* * * * *` trigger covers all opportunities in [the registry](registry.mjs).
Each minute checks only the slots due now. A tick a minute late is discarded.
Declare production names in `vars.TRIGGERS.enroll`. Set `default` and
`overrides` there. Enrollment is required even when the default is on.

- `cloudflare_primary` acts at the normal start.
- `github_primary` gives native scheduling seven minutes.
- `off` suppresses external starts for that feed. No token is minted without a due route.

For example, an **unapplied** first-group configuration after source, settlement
and credential review would replace the corresponding Wrangler sections with

```json
{
  "triggers": {"crons": ["* * * * *"]},
  "vars": {"TRIGGERS": {
    "default": "cloudflare_primary",
    "enroll": ["scan", "snotel", "swe", "reservoirs"],
    "overrides": {}
  }}
}
```

Omit Reservoirs until the existing controller authenticates the previous owner
against the integrated source. A previous Reservoirs terminal record checks
that workflow too. A separately verified SWE terminal source can permit a
Reservoirs-only workflow change. Never overwrite protected history to make a
cutover fit. Update the SWE and SMS reviewed peer bindings together.

## Admission

The Worker checks the recent workflow inventory, then makes at most one
dispatch POST for a target per invocation. A lost response permits one bounded
history observation. A subsequent overlapping tick might still create a run.
Never equate a dispatch, a completed workflow or an old observation with a
new delivery. Read the preparation decision, accounting, actual check time,
source dates, publication classification and Pages generation separately.

Soil and SWE retain their authenticated daily gates for both trigger types.
The Worker never invokes the early SWE backup as a manual request. Other
enrolled routes use [receiver admission](receive.mjs) after checkout. GitHub
creation time selects the latest real opportunity, including Pacific daylight
transitions. A new App run must arrive within ten minutes and still be in
that opportunity at the gate. The receiver verifies the App's first attempt,
bot ID, event, source, workflow, repository and complete run-number sequence
back through the preceding boundary. Earlier matching starts take precedence
over the App.

A later native start yields to active or potentially spent App work. For a
producer with a receiver, an earlier App gate can leave the opportunity open
even when the run succeeded. The authenticated first-attempt jobs must match
the source and show successful checkout, a successful or failed gate, every
remaining preparation step skipped, successful cleanup and an empty skipped
publisher. A completed source check with unchanged observations still counts.
Missing or inconsistent evidence defers work.

An authorized rerun of a scheduled event retains its native identity. The
receiver checks the actual attempt against GitHub and keeps the same overlap
checks. The App cannot replay an event. Existing CDEC first-attempt and
standing daily restrictions still apply. The receiver never initiates a retry.

Human dispatch keeps product-specific semantics. A prior manual production
request suppresses the automated duplicate. A positively identified forecast
dry run or Delta canary does not. Delta automation runs the Pacific same-report
check. Its human bypass and separate canary controls remain human choices.
Explicit publication is selected for Winter Storm Levels, CNRFC and CBRFC.
QPF retains automatic complete-cycle discovery. Each fallback minute remains
a distinct opportunity with the existing cycle and availability rules.

Wind enrollments target only the existing watchdog. One request covers the
subset due together. Mixed preferences can produce a second, disjoint subset
after grace. Its serialized job checks authenticated earlier selections, leaves
opted-out feeds to native checks and retains the watchdog's stale, coverage,
active-job and cooldown decisions. No direct external wind writer is eligible.

## Security and rollback

Use one GitHub App installed only on this repository, with Actions write and
mandatory Metadata read. Actions write is broader than dispatch. Grant no
Contents write, administration or provider permissions. Keep the numeric
App ID, installation ID and unencrypted PKCS#8 PEM **only** in encrypted
Worker secret bindings `APP_ID`, `INSTALLATION_ID`, `APP_KEY`. Never
commit a local secret file. Pin the separate numeric bot user ID in GitHub
repository variable `BRIM_TRIGGER_ACTOR_ID` before enabling the Worker.
Confirm the real actor and job-token read permissions under hosted execution.
The receiver uses only the existing GitHub job token for its narrow reads.

The [installation-token endpoint](https://docs.github.com/en/rest/apps/apps#create-an-installation-access-token-for-an-app)
receives a fresh RS256 JWT at a due tick. An installation token is scoped to
one repository and discarded after that tick. The [workflow dispatch API](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event)
uses version `2026-03-10`, fixed main and typed inputs. Verify the numeric
run ID from HTTP 200 by reading GitHub directly. Never follow returned URLs.
Each request has an eight-second timeout, redirects disabled and a streaming
1 MiB cap, reduced to 16 KiB for token and dispatch responses. History uses
at most two pages of 30. Receiver job inspection stops after three requests.

Disable external starts by setting default off, removing overrides and
enrollment and clearing cron in the same config. Confirm propagation. Preserve
the bot identity binding until all affected opportunities have closed. For
urgent revocation suspend the App installation and revoke its credentials.
Do not cancel producers, reset spent days, clear holds or roll back authority
without independently verifying current source and accounting.

Offline checks use `node --test ops/external-trigger/test.mjs` with Ruby YAML
and native Web Crypto. Use an egress-denied environment. Verify the account's
[Cron Triggers](https://developers.cloudflare.com/workers/configuration/cron-triggers/),
[limits](https://developers.cloudflare.com/workers/platform/limits/) and
[secret bindings](https://developers.cloudflare.com/workers/configuration/secrets/)
before any separately approved deployment.

## One scheduled diagnostic

The owner can separately authorize [the proof entry](proof.mjs) for one
UTC minute against the [manual check](../../.github/workflows/qa-external-trigger.yml).
Use an isolated temporary config on the same Worker, no HTTP routes and
one day/month UTC cron. Keep the production config off. The proof requires
a fresh workflow with no runs. Set `PROOF.actor` to the decimal bot user ID
and `PROOF.window` to the minute's Unix milliseconds, a random 32-character
lowercase hex nonce and the source SHA-256, separated by slashes. Mirror them
in `BRIM_TRIGGER_PROOF_ACTOR_ID` and `BRIM_TRIGGER_PROOF_WINDOW` only.
The fingerprint hashes compact JSON of sorted path, mode and object ID
triples for all leaves outside `docs/data/`. These identifiers are public.

Allow for cron propagation. Compare logging times with independent native
run and job times. Check for duplicate invocations and runs even on success.
Never resend on ambiguity. After the result or expiry, clear cron, restore
the off entry, verify the live settings and remove both proof variables.
Retire this diagnostic at the first approved production commissioning or
standing cutover. It proves no provider delivery or ongoing reliability.
