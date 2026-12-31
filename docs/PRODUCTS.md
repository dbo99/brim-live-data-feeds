# BRIM live-feed product inventory

This is the authoritative human-readable inventory for products published by
the public live-feed repository. It describes current implementation without
turning volatile sample counts or file sizes into guarantees.

Machine-readable files remain authoritative for their current serialized
fields. The producer-to-consumer interface and change policy are owned by
[BRIM_CONSUMER_CONTRACT.md](BRIM_CONSUMER_CONTRACT.md). Publication and
last-known-good behavior are owned by
[PUBLISHING_AND_OPERATIONS.md](PUBLISHING_AND_OPERATIONS.md).

Baseline audited: 2026-07-24; the audited commit is recorded in
[README.md](README.md).

## Product status vocabulary

- **Canonical consumer product** — a path directly fetched by the private BRIM
  consumer.
- **Compatibility output** — retained for older or non-BRIM consumers; not the
  preferred current BRIM entry point.
- **Producer/QA metadata** — summary or trace metadata useful for diagnosis but
  not currently fetched by BRIM.
- **Static/manual context** — tracked context prepared outside the scheduled
  writer and fetched with a live product.
- **Sandbox/preview** — diagnostic output that is not an official product.
- **Ownership unclear** — tracked output whose current consumer or refresh
  owner has not been established.

## Inventory at a glance

Schedules below are UTC unless a row explicitly names a native IANA timezone.
The two major-basin workflows use `America/Los_Angeles`: CNRFC runs at 10:56
and 16:56 Pacific, and CBRFC runs at 08:14 Pacific. The native timezone follows
Pacific standard/daylight changes. Cadence describes a nominal trigger.
Effective admission depends on workflow registration, the product's active
authority and its deployed checks. Compare
those facts with the latest validated generation. A scheduled writer also
supports `workflow_dispatch` unless noted otherwise.

| Family | Declared product ID | Provider | Writer cadence | Preferred BRIM entry point | Formal manifest |
|---|---|---|---|---|---|
| CDEC reservoir | Not declared | California Data Exchange Center, with limited CNRFC and USACE context | Every 3 hours at :29 | `docs/data/cdec_reservoir_latest.geojson` | No |
| Major water-supply basin forecasts | `major_water_supply_basin_forecasts` | California-Nevada River Forecast Center | 10:56 and 16:56 via native `America/Los_Angeles` schedule | `docs/data/major_water_supply_basin_forecasts.json` | No |
| CBRFC Colorado River water-supply forecasts | `cbrfc_major_water_supply_forecasts` | Colorado Basin River Forecast Center | 08:14 via native `America/Los_Angeles` schedule | `docs/data/cbrfc_major_water_supply_forecasts.json` | No |
| CoCoRaHS precipitation | Not declared | CoCoRaHS | 00:37, 08:37, 16:37 | CA and CONUS GeoJSON files | No |
| Delta operations | Not declared | California DWR | 09:30 and 10:30 via native America/Los_Angeles schedule; already-current reports skip acquisition | Features, summary, and X2 reference | No |
| GFS wind | `gfs_surface_wind` | NOAA/NCEP GFS | Hourly at :47 | GFS manifest | Yes |
| HRRR wind | `hrrr_surface_wind` | NOAA/NCEP HRRR | Hourly at :33 | HRRR manifest | Yes |
| NBM wind guidance | Not declared | NOAA/NCEP NBM | 01:23, 07:23, 13:23, 19:23 | NBM manifest | Yes |
| NBM QPF | `nbm_qpf` | NOAA/NWS/NCEP/MDL NBM | 02:18/08:18/14:18/20:18 and fallback 03:10/09:10/15:10/21:10 | `docs/data/nbm-qpf/nbm_qpf_manifest.json` | Yes |
| ASOS/AWOS observed wind | `asos_awos_wind_obs` | NOAA Aviation Weather Center METAR cache | Twice hourly at :17 and :42 | GeoJSON, summary, and manifest | Yes |
| USGS streamflow | Not declared | USGS Water Data API | Every 4 hours at :23 | GeoJSON and summary | No |
| USGS groundwater | Not declared | USGS Water Data API | Daily at 13:41 | GeoJSON and summary | No |
| SNOTEL SMS | `snotel-sms-current-wy` | USDA NRCS | 13:37 and 18:11 UTC, plus manual refresh under the same standing allowance | `docs/data/snotel-sms/index.json` | Two-file index |
| SCAN soil moisture | Not declared | USDA NRCS AWDB | 14:30 and 19:43 UTC, plus manual refresh under the same standing allowance | GeoJSON plus current-WY and historical context | No |
| Snow-pillow SWE | Not declared | USDA NRCS AWDB and CDEC | 07:07 and 23:07 Pacific under slot authority, shared with manual refresh | GeoJSON plus current-WY and historical context | No |
| Winter Storm Levels | `winter_storm_levels` | NOAA/NWS/NCEP NBM | Guarded primary 02:08/08:08/14:08/20:08 and fallback 02:54/08:54/14:54/20:54; manual dry run or explicit `main` publication | `docs/data/winter-storm-levels/winter_storm_levels_manifest.json` | Yes |

The absence of a declared product ID or manifest is a current contract gap,
not permission to assign an identifier casually. A later versioned manifest
migration may establish IDs after producer and consumer review.


Optional CNRFC observed-storage lookups share a three-minute elapsed budget across stations, retries, redirect chains and pauses. Valid fallback observations retain their own observation times. The existing CDEC publication floor still applies.

## Writer ownership and public path classification

All paths in this table are repository-relative. GitHub Pages removes the leading
`docs/` segment from the hosted URL. A wildcard identifies a rolling set, not
permission for a workflow to stage arbitrary files in that directory.

“Writer-managed” means generated or explicitly staged by the scheduled workflow.
It does not mean every such file is a canonical consumer product.

| Family | Scheduled writer-managed outputs | Consumer/operations role |
|---|---|---|
| CDEC reservoir | `docs/data/cdec_reservoir_latest.geojson`<br>`docs/data/cdec_reservoir_latest_summary.json` | Both are canonical consumer products |
| Major water-supply basin forecasts | `docs/data/major_water_supply_basin_forecasts.json` | Canonical geometry-free consumer product after the first accepted writer run; the implementation does not seed a hand-authored or live-test payload |
| CBRFC Colorado River water-supply forecasts | `docs/data/cbrfc_major_water_supply_forecasts.json` | Separate canonical geometry-free consumer product after its first accepted writer run; the implementation does not seed a hand-authored or live-test payload |
| CoCoRaHS | `docs/data/cocorahs_daily_precip_ca_latest.geojson`<br>`docs/data/cocorahs_daily_precip_ca_latest_summary.json`<br>`docs/data/cocorahs_daily_precip_conus_latest.geojson`<br>`docs/data/cocorahs_daily_precip_conus_latest_summary.json` | All four are canonical consumer products |
| Delta operations | `docs/data/delta_ops_daily_summary.json`<br>`docs/data/delta_ops_daily_summary_features.geojson`<br>`docs/data/delta_ops_daily_summary_summary.json`<br>`docs/data/delta_ops_x2_reference.geojson` | Features, compact summary, and X2 reference are canonical; `delta_ops_daily_summary.json` is producer/QA metadata with unresolved consumer ownership |
| GFS wind | `docs/data/wind/gfs_surface_wind_feed_manifest.json`<br>`docs/data/wind/gfs/surface/*.json`<br>`docs/data/wind/gfs_surface_wind_latest.json`<br>`docs/data/wind/gfs_surface_wind_latest_summary.json` | Manifest and selected rolling target are canonical; latest JSON/summary are compatibility outputs |
| HRRR wind | `docs/data/wind/hrrr_surface_wind_feed_manifest.json`<br>`docs/data/wind/hrrr/surface/*.json`<br>`docs/data/wind/hrrr_surface_wind_latest.json`<br>`docs/data/wind/hrrr_surface_wind_latest_summary.json` | Manifest and selected rolling target are canonical; latest JSON/summary are compatibility outputs |
| NBM wind guidance | `docs/data/wind/nbm_wind_guidance_feed_manifest.json`<br>`docs/data/wind/nbm/guidance/*.geojson`<br>`docs/data/wind/nbm_wind_guidance_latest_summary.json` | Manifest and selected target are canonical; summary is producer/QA metadata |
| NBM QPF | `docs/data/nbm-qpf/nbm_qpf_manifest.json`<br>`docs/data/nbm-qpf/nbm/qpf/*.webp`<br>`docs/data/nbm-qpf/nbm/qpf/*.u16le.gz` | Canonical manifest and immutable image/numeric target root. The manifest is the only mutable product path; consumers resolve both representations from it. |
| ASOS/AWOS | `docs/data/wind/asos_awos_wind_latest.geojson`<br>`docs/data/wind/asos_awos_wind_latest_summary.json`<br>`docs/data/wind/asos_awos_wind_feed_manifest.json` | All three are canonical consumer/status products |
| USGS streamflow | `docs/data/usgs_streamflow_latest_ca.geojson`<br>`docs/data/usgs_streamflow_latest_ca_summary.json` | Both are canonical consumer products |
| USGS groundwater | `docs/data/usgs_groundwater_latest_ca.geojson`<br>`docs/data/usgs_groundwater_latest_ca_summary.json` | Both are canonical consumer products |
| SNOTEL SMS | `docs/data/snotel-sms/index.json`<br>`docs/data/snotel-sms/current-wy.json` | The trusted index identifies and binds one current-WY payload. Verify its predecessor and the intended reader’s acceptance. |
| SCAN soil moisture | `docs/data/scan_soil_moisture_latest.geojson`<br>`docs/data/scan_soil_moisture_latest_summary.json`<br>`docs/data/scan_soil_moisture_current_wy_trace.csv`<br>`docs/data/scan_soil_moisture_current_wy_trace_summary.json`<br>`docs/data/scan_depth_style.csv`<br>`docs/data/scan_soil_moisture_release.json` (additive Pages record) | Latest, summary, and trace are canonical; trace summary is producer/QA metadata; depth style is consumer context. `docs/data/scan_sms_waterday_percentiles.csv`, `docs/data/scan_sms_monthly_context.csv`, and `docs/data/scan_sms_prior_wy_fallback_traces.csv` are separately managed consumer context |
| Snow-pillow SWE | `docs/data/snow_pillow_latest.geojson`<br>`docs/data/snow_pillow_latest_summary.json`<br>`docs/data/snow_pillow_current_wy_trace.csv`<br>`docs/data/snow_pillow_current_wy_trace_summary.json`<br>`docs/data/snow_pillow_release.json` (additive Pages record) | Latest, summary, and trace are canonical; trace summary is producer/QA metadata. `docs/data/snow_pillow_swe_waterday_percentiles.csv`, `docs/data/snow_pillow_swe_monthly_context.csv`, `docs/data/snow_pillow_swe_prior_wy_fallback_traces.csv`, and `docs/data/snow_pillow_swe_normal_medians.csv` are static/manual consumer context |
| Winter Storm Levels | `docs/data/winter-storm-levels/winter_storm_levels_manifest.json`<br>`docs/data/winter-storm-levels/nbm/snow-level/*.geojson` | Manifest and selected rolling targets are canonical. Attempt diagnostics and standalone QA remain workflow artifacts/nonproduction files. |

Context files are part of consumer behavior even when the scheduled writer does
not regenerate them. A file's presence in this table does not change its current
ownership.

## 1. CDEC reservoir

- **Purpose:** Current reservoir storage and operational source links for
  California-focused screening.
- **Workflow:** [`.github/workflows/build-cdec-reservoir-feed.yml`](../.github/workflows/build-cdec-reservoir-feed.yml).
- **Producer:** [`scripts/build_cdec_reservoir_latest.R`](../scripts/build_cdec_reservoir_latest.R).
- **Provider coordination:** The read-only collector and SWE share the CDEC
  control ref for covered requests, retries and redirects. The trusted controller
  authenticates ownership and records completion or backoff. A timed hold expires
  at its verified UTC deadline. Unresolved ownership or ambiguous directives
  block Reservoirs. Only SWE can qualify for the narrowly scoped continuation
  in section 11 when enabled. Reservoir scheduling and publication
  remain independent.
- **Sources:** CDEC latest sensor-15 table, CDEC daily reservoir report,
  curated station/capacity inputs, selective CNRFC observed storage fallback,
  and USACE availability context.
- **Canonical outputs:**
  [`cdec_reservoir_latest.geojson`](data/cdec_reservoir_latest.geojson) and
  [`cdec_reservoir_latest_summary.json`](data/cdec_reservoir_latest_summary.json).
- **Format/domain/CRS:** GeoJSON points for the curated California reservoir
  index; longitude/latitude is WGS84-compatible. No machine CRS declaration is
  currently standardized.
- **Principal units:** acre-feet, million acre-feet, percent capacity, feet,
  and cubic feet per second where present.
- **Time model:** Feed build time, source observation time, display observation
  time, source-specific daily report date, and calculated age are distinct.
  UTC is retained for machine fields; BRIM presents Pacific Time.
- **Freshness:** Feature properties identify observations older than 12 and 24
  hours. BRIM renders these as caution and stale states.
- **Fallback:** Display priority is CDEC latest, then CDEC daily-midnight
  storage, then selective CNRFC observed/current fallback. Missing is not
  treated as zero. Screen each storage reading before selection. Keep finite,
  nonnegative acre-feet, including zero and above-capacity observations.
  Withholding a value never expands the selective fallback request list.
  Retain affected stations and independent observations even when no display
  value survives. The summary reports exclusions and counts usable storage.
- **QA/empty policy:** The producer requires a minimum usable latest-row count
  unless degraded publication is explicitly enabled. If neither latest nor
  daily storage yields usable values, the build stops.
- **Attribution:** California DWR/CDEC, CNRFC, USACE, and source URLs carried in
  the product.
- **Known gaps:** No manifest, common schema version, checksum, producer commit,
  or contractual payload range.

## 2. CoCoRaHS precipitation

- **Purpose:** Volunteer-observed approximate prior-24-hour precipitation,
  offered as separate California and CONUS layers.
- **Workflow:** [`.github/workflows/build-cocorahs-daily-precip-feed.yml`](../.github/workflows/build-cocorahs-daily-precip-feed.yml).
- **Producer:** [`scripts/build_cocorahs_daily_precip_latest.R`](../scripts/build_cocorahs_daily_precip_latest.R).
- **Source:** CoCoRaHS DailyPrecipObs API. The normal producer retrieves a
  paginated CONUS result and derives the California subset from those station
  records.
- **Canonical outputs:** CA and CONUS
  `cocorahs_daily_precip_*_latest.geojson` files and their summaries under
  [`docs/data`](data/).
- **Format/domain/CRS:** GeoJSON points in longitude/latitude for the retrieved
  CONUS set and its derived California subset.
- **Principal units:** English-unit precipitation and snow fields. Each station
  has its own observation time; this is not one uniform layer-wide clock.
- **Time model:** Observation, entry, source-window, and feed-build times are
  separate. BRIM displays user-facing times in Pacific Time.
- **Freshness/fallback:** No formal feed-wide stale threshold or fallback
  product is implemented. A prior valid official product remains only when the
  workflow fails or rejects a candidate before publication.
- **QA/empty policy:** Requests retry and station reports are deterministically
  deduplicated. After latest-report selection and before the CA/CONUS split, the
  producer omits retained observations whose station name is absent, null,
  NA/NaN-like, empty, or whitespace-only. Zero through 10 omissions allow
  candidate construction; 11 or more fail closed. Every run logs the retained
  counts before and after this filter, the omission count, the threshold, and
  at most 10 station/report identifiers. The canonical summaries and matching
  GeoJSON metadata add `omitted_missing_station_name`; feature schema is
  unchanged. The producer still lacks a contractual minimum feature count and
  a strong all-pages completeness gate, so a valid but truncated response is a
  known risk.
- **Attribution:** Community Collaborative Rain, Hail and Snow Network with
  station URLs.
- **Known gaps:** No manifest or schema version; completeness, freshness,
  maximum payload, and empty-result policy are not formalized.

## 3. Delta operations

- **Purpose:** A compact map representation of DWR Delta Operations Daily
  Summary metrics and X2 river-kilometer context.
- **Workflow:** [`.github/workflows/build-delta-ops-daily-summary.yml`](../.github/workflows/build-delta-ops-daily-summary.yml).
- **Producer:** [`scripts/build_delta_ops_daily_summary.R`](../scripts/build_delta_ops_daily_summary.R).
- **Source:** The default route remains the bounded California DWR Delta
  Operations Daily Summary PDF plus curated location and X2 lookup inputs.
  `scripts/delta_ops_email.py` normalizes PDF text and private saved MIME into
  one complete 17-field report. Plain/HTML alternatives must agree; the report
  heading supplies the date. Signs, zero, approximation and decimal text survive.
  Required numeric fields cannot silently become null or zero. Annotated
  diversion percentages retain their number and display the reported averaging
  period once, for example `Diverted: 62.9% (14-day avg)`.
- **Optional Gmail source (not activated):** `scripts/delta_ops_gmail.py` uses
  only `gmail.readonly`, verifies the expected account, and bounds list/get
  retrieval. Ordinary use is main-only and default-off. Eligibility requires
  the exact approved DWR From identity compiled into the reader, independently
  verified aligned `public.govdelivery.com` RSA-SHA256 DKIM over the full body,
  and signed identity/MIME headers. Copied receiver claims, subject text and
  saved messages do not establish trust. DKIM verifies signing responsibility,
  not that a message was never forwarded. Optional pinned dkimpy/dnspython
  dependencies are needed only for email; unavailable verification permits the
  bounded PDF fallback. See [configuration and limits](PUBLISHING_AND_OPERATIONS.md#delta-optional-gmail-setup-and-release-controls).
- **Whole-report selection:** A verified current-day email may be selected
  without PDF comparison. Otherwise the existing PDF route is invoked at most
  once. A newer acceptable whole report wins; agreeing same-date reports prefer
  email. Same-date scientific conflicts quarantine that date until a later
  acceptable report. A trusted malformed in-window report needs independent
  same/later PDF recovery or a later trusted email. An unblocked lagging email
  may survive PDF failure within seven days. Untrusted messages impose no
  correction barrier. Duplicate reports do not add evidence; an incomplete
  mailbox scan discards its partial email set before independent PDF fallback.
- **Canonical BRIM outputs:**
  [`delta_ops_daily_summary_features.geojson`](data/delta_ops_daily_summary_features.geojson),
  [`delta_ops_daily_summary_summary.json`](data/delta_ops_daily_summary_summary.json),
  and [`delta_ops_x2_reference.geojson`](data/delta_ops_x2_reference.geojson).
- **Producer/QA metadata:** [`delta_ops_daily_summary.json`](data/delta_ops_daily_summary.json)
  contains parsed values but is not referenced by the current BRIM registry.
- **Format/domain/CRS:** GeoJSON operational points and X2 reference points in
  WGS84-compatible longitude/latitude, plus JSON summaries.
- **Principal units:** cfs, km, TAF, KAF/day, and source-specific percentages.
- **X2 parsing:** The labeled PDF row accepts `=`, `<`, `>`, `<=`, `>=`, `≤`
  and `≥`, including decimal thresholds and whitespace/wrapped-row variation.
  `x2_position_km` in the summary and `value_numeric` on `x2_position_current`
  retain the reported numeric threshold in km, with the existing nearest-reference
  map placement; an inequality is a bound, never an inferred midpoint.
  Additive `x2_position_relation` preserves the operator in the summary,
  parsed-values metadata and X2 feature. Raw values and labels retain inequalities
  and source decimal text; equality raw values/labels keep their existing form.
  Missing/malformed X2 stays unavailable, with no X2 feature and null summary
  value/relation. Whole-report normalization and strict candidate validation
  apply as described in this section.
  Offline regression: `Rscript tests/test_delta_ops_x2.R`.
- **Time model:** Report date, X2 position date, feed build UTC, and Pacific
  build time are distinct.
- **Schedule:** Two daily opportunities at 09:30 and 10:30 in native
  `America/Los_Angeles`, including weekends and following PST/PDT without
  seasonal edits. The cadence governs both optional email and the existing
  PDF/default fallback; it does not enable Gmail. The second opportunity may
  skip acquisition if today's report is already published. Scheduled starts
  are not guaranteed, and arrivals after the final actual check can miss
  same-day acquisition. Mailbox arrival and a subject-labelled date are timing
  evidence only, not validated report science.
- **Freshness:** The producer rejects future report dates by default and a
  report lag greater than seven days. Scheduled attempts skip work when the
  current local report date is already published. Manual dispatch bypasses that
  precheck, but publication still retains the current product for a same-date
  or older report; recovery through the existing publisher needs a newer report.
- **PDF retrieval:** `scripts/delta_ops_pdf_transport.R` requires HTTP 2xx,
  at least 1 KiB, leading `%PDF-` magic and a final `%%EOF` line (only PDF
  whitespace may follow, checked within the last 2 KiB) before Poppler.
  Missing/empty MIME, `application/pdf`, `application/x-pdf`,
  `application/octet-stream` and `binary/octet-stream` are accepted only when
  those byte checks pass; other explicit MIME types are rejected. Each request
  has a 10-second connection limit, 30-second total timeout and five-redirect
  limit. Transient curl failures, HTTP 408/425/429/5xx, missing HTTP status and
  successful non-PDF responses receive at most three attempts with 1- and
  2-second backoff. Permanent HTTP/request failures and PDF parser errors do
  not retry. The optional Gmail selection path adds no outer PDF retry loop.
  No CWC fallback is implemented.
- **QA/empty policy:** Retrieval rejection stops before Poppler and output
  writes; the isolated candidate is not uploaded and the prior canonical
  four-file product remains unchanged. New candidates require the exact
  operational feature set, all 17 source and seven derived fields, coherent
  geometry, units, finite values, dates, provenance and calculations. Candidate
  and staged callbacks repeat strict validation. Prior-only legacy validation
  tolerates historical provenance and the older annotated-percentage defect for
  comparison; new candidates cannot use that tolerance. A newer strict candidate
  can replace that legacy prior; same/older dates remain no-ops. Four destination
  copies are not an atomic filesystem transaction. Review-only replay artifacts
  cannot enter production publication.
  Offline checks: `Rscript tests/test_delta_ops_pdf_transport.R`,
  `python3 -m unittest -v tests/test_delta_ops_pdf_integration.py` (localhost
  only), `Rscript tests/test_delta_ops_x2.R`, and the Delta cases in
  `tests/test_phase2_product_publishers.py`. Email/Gmail regressions are
  `tests/test_delta_ops_email.py` and `tests/test_delta_ops_gmail.py`; Delta
  workflow tests execute the canary decisions and extracted shell logic offline.
- **Prepared manual Gmail test:** `gmail_canary` defaults false. A separately
  approved true dispatch requires main and an exact `canary_source_sha` matching
  both event and checkout before credentials are exposed. It can exercise Gmail
  while ordinary ingestion remains disabled, but always excludes publication.
  PDF-only fallback is a held Gmail proof. See [workflow controls](WORKFLOW_AND_PRODUCT_STANDARDS.md#delta-nonpublishing-gmail-test-mode).
- **Attribution:** California Department of Water Resources; preliminary data
  warning remains visible.
- **Known gaps:** No manifest/schema version and no documented status for the
  parsed-values compatibility/metadata file.

## 4. GFS wind

- **Purpose:** Manifest-selected NOAA GFS 10-m wind fields for browser targets
  around current time and +24 hours.
- **Workflow:** [`.github/workflows/build-gfs-wind-latest.yml`](../.github/workflows/build-gfs-wind-latest.yml).
- **Producer:** [`scripts/build_gfs_wind_latest.R`](../scripts/build_gfs_wind_latest.R).
- **Source:** NOAA/NCEP GFS 0.25-degree model data.
- **Canonical entry point:**
  [`gfs_surface_wind_feed_manifest.json`](data/wind/gfs_surface_wind_feed_manifest.json).
- **Rolling product:** JSON U/V grids beneath
  [`docs/data/wind/gfs/surface`](data/wind/gfs/surface/).
- **Compatibility outputs:** `docs/data/wind/gfs_surface_wind_latest.json` and
  `docs/data/wind/gfs_surface_wind_latest_summary.json`.
  Current BRIM consumption is manifest-driven.
- **Format/domain/CRS:** Gridded JSON with paired U/V records, grid headers,
  reference time and forecast hour. Coordinates are longitude/latitude.
- **Principal units:** m/s in grid records; BRIM derives user-facing mph.
- **Time model:** Model cycle/reference, forecast hour, valid time, generation
  time, and local display time are separate.
- **Freshness:** Current manifest declares a nine-hour stale threshold. The
  watchdog separately checks manifest age and required time coverage.
- **QA/empty policy:** Minimum GRIB and JSON sizes, data decoding, finite wind
  statistics, and at least one usable entry are required. The current producer
  can still publish a partial target set if some entries fail.
- **Attribution:** NOAA/NCEP GFS.
- **Known gaps:** No JSON Schema, checksum, producer commit, publication time,
  or strict required-target completeness gate.

## 5. HRRR wind

- **Purpose:** High-resolution rolling 10-m wind fields for Current, +6-hour,
  and +12-hour browser targets.
- **Workflow:** [`.github/workflows/build-hrrr-wind-latest.yml`](../.github/workflows/build-hrrr-wind-latest.yml).
- **Producer:** [`scripts/build_hrrr_wind_latest.R`](../scripts/build_hrrr_wind_latest.R).
- **Source:** NOAA/NCEP HRRR model data processed with wgrib2 and R.
- **Canonical entry point:**
  [`hrrr_surface_wind_feed_manifest.json`](data/wind/hrrr_surface_wind_feed_manifest.json).
- **Rolling product:** JSON grids beneath
  [`docs/data/wind/hrrr/surface`](data/wind/hrrr/surface/).
- **Compatibility outputs:** `docs/data/wind/hrrr_surface_wind_latest.json` and
  `docs/data/wind/hrrr_surface_wind_latest_summary.json`.
- **Format/domain/CRS:** Paired U/V grid records in longitude/latitude JSON.
- **Principal units:** m/s in product records; BRIM displays mph.
- **Time model:** Model cycle, forecast hour, valid time, generation time and
  Pacific display time.
- **Freshness:** Current manifest declares four hours. BRIM selects the nearest
  entry with a maximum target error of 2.1 hours.
- **QA/empty policy:** GRIB inventory, earth-relative wind, grid orientation,
  expected dimensions, file size, decoded entries and target proximity are
  checked. Some target failures can remain represented in the manifest.
- **Fallback:** If a selected field later fails to load, BRIM may keep the
  previously displayed in-session field. That browser behavior is not a
  repository-level archived fallback.
- **Attribution:** NOAA/NCEP HRRR.
- **Known gaps:** No common schema/checksum/provenance envelope.

## 6. NBM wind guidance

- **Purpose:** NBM sustained-wind and gust percentile guidance for +6, +12,
  +24, and +48 hour choices.
- **Workflow:** [`.github/workflows/build-nbm-wind-guidance-latest.yml`](../.github/workflows/build-nbm-wind-guidance-latest.yml).
- **Producer:** [`scripts/build_nbm_wind_guidance_latest.R`](../scripts/build_nbm_wind_guidance_latest.R).
- **Source:** NOAA/NCEP National Blend of Models.
- **Canonical entry point:**
  [`nbm_wind_guidance_feed_manifest.json`](data/wind/nbm_wind_guidance_feed_manifest.json).
- **Rolling product:** GeoJSON files beneath
  [`docs/data/wind/nbm/guidance`](data/wind/nbm/guidance/).
- **Producer/QA metadata:**
  `docs/data/wind/nbm_wind_guidance_latest_summary.json`.
- **Format/domain/CRS:** Land-masked GeoJSON grid points in longitude/latitude.
- **Principal units:** mph for p10/p50/p90 sustained wind and gust; direction in
  degrees/cardinal text.
- **Time model:** Cycle and forecast hour identify a fixed forecast. Its
  `target_lead_hours` describes the display horizon at generation time. If
  both manifests select that forecast, the newer selection may shorten the
  lead when both windows resolve to that forecast hour and all other target
  bytes match. The selected target and manifest must agree.
- **Freshness:** Manifest coverage and cycle availability are more meaningful
  than one simple stale field. BRIM selects within 3.1 hours of a target.
- **QA/empty policy:** Complete source field sets, field coverage, grid
  alignment, finite values and minimum retained land points are required.
- **Regrid precision:** Intermediate regridded GRIBs use IEEE float storage
  until final one-decimal mph serialization. Reusing the source's scaled
  packing can independently round equal percentiles into a crossed range.
  The publication validator still rejects negative, nonfinite or unordered
  percentiles and requires all seven configured current/support targets.
- **Fallback:** BRIM may retain the previously displayed in-session field after
  a selected-entry failure.
- **Attribution:** NOAA/NCEP NBM.
- **Known gaps:** Manifest has `feed_version` but no `product_id`, common stale
  field, checksum, schema version or producer commit.

## 7. ASOS/AWOS observed wind

- **Purpose:** Recent METAR/ASOS station wind speed, direction and gusts.
- **Workflow:** [`.github/workflows/build-asos-awos-wind-latest.yml`](../.github/workflows/build-asos-awos-wind-latest.yml).
- **Producer:** [`scripts/build_asos_awos_wind_latest.R`](../scripts/build_asos_awos_wind_latest.R).
- **Source:** NOAA Aviation Weather Center compressed METAR cache.
- **Canonical outputs:** ASOS GeoJSON, summary, and
  [`asos_awos_wind_feed_manifest.json`](data/wind/asos_awos_wind_feed_manifest.json).
- **Format/domain/CRS:** “Hydrologic California + adjacent basins” GeoJSON
  station points in longitude/latitude. The current bounding box is west
  -125.5, east -112.0, south 31.0, north 44.0.
- **Principal units:** knots, mph and m/s; direction in degrees/cardinal text.
- **Time model:** Observation time UTC/Pacific, age, build time and generation
  time.
- **Freshness:** Producer manifest declares stale after two hours. BRIM
  distinguishes recent, caution and older observations using observation age.
- **QA/empty policy:** Invalid coordinates/winds and observations outside the
  configured age/domain window are removed; fewer than 25 features stops the
  producer.
- **Attribution:** NOAA Aviation Weather Center and raw METAR text.
- **Known gap:** Canonical Git contains RTW019. Separate RTW020-oriented
  integration/recovery material has not been promoted into canonical history.
  It is not current official source.

## 8. USGS streamflow

- **Purpose:** Latest continuous discharge and gage height for a curated
  California station index, with optional compact history and CNRFC links.
- **Workflow:** [`.github/workflows/build-usgs-streamflow-latest-ca.yml`](../.github/workflows/build-usgs-streamflow-latest-ca.yml).
- **Producer:** [`scripts/build_usgs_streamflow_latest_ca.R`](../scripts/build_usgs_streamflow_latest_ca.R).
- **Source:** USGS Water Data API latest-continuous values and optional daily
  context.
- **Canonical outputs:**
  [`docs/data/usgs_streamflow_latest_ca.geojson`](data/usgs_streamflow_latest_ca.geojson)
  and
  [`docs/data/usgs_streamflow_latest_ca_summary.json`](data/usgs_streamflow_latest_ca_summary.json).
- **Format/domain/CRS:** Curated station GeoJSON in longitude/latitude.
- **Principal units:** discharge in cfs, stage in feet, observation age in
  hours.
- **Time model:** Discharge and stage timestamps/ages, query window, optional
  history window and feed build time.
- **Freshness:** Feature flags identify discharge older than 6, 24 and 72
  hours. BRIM draws only stations with a current discharge or stage value.
- **QA/empty policy:** The builder retains the static station-index check and
  requires at least 100 distinct indexed sites with a timestamped, finite
  latest discharge. Measured zero counts. Stage-only stations and daily history
  contribute no discharge observations. Below the floor, both prior files are
  retained. The publisher independently checks the candidate features and summary.
- **Attribution:** USGS provisional data, with official station/rating links
  and optional CNRFC/HADS/APRFC links.

## 9. USGS groundwater

- **Purpose:** Latest/recent groundwater field measurements for a curated
  California-centered candidate index, with optional compact history context.
- **Workflow:** [`.github/workflows/build-usgs-groundwater-latest-ca.yml`](../.github/workflows/build-usgs-groundwater-latest-ca.yml).
- **Producer:** [`scripts/build_usgs_groundwater_latest_ca.R`](../scripts/build_usgs_groundwater_latest_ca.R).
- **Source:** USGS Water Data API field measurements, normally through
  `dataRetrieval` with a direct OGC request as the per-chunk transport fallback;
  optional candidate-index value fallback and locally prepared history summary.
  `USGS_GW_ALLOW_INDEX_FALLBACK=true` controls only the later value fallback for
  sites without a usable API measurement. It does not enable the direct request
  path and cannot bypass API retrieval QA.
- **Canonical outputs:**
  [`docs/data/usgs_groundwater_latest_ca.geojson`](data/usgs_groundwater_latest_ca.geojson)
  and
  [`docs/data/usgs_groundwater_latest_ca_summary.json`](data/usgs_groundwater_latest_ca_summary.json).
- **Format/domain/CRS:** Point GeoJSON in longitude/latitude.
- **Principal units:** depth to water in feet below ground/land surface where
  applicable; source units and vertical datum are retained.
- **Time model:** Measurement date/time, last-modified time, query window,
  measurement age and feed build time.
- **Freshness:** BRIM distinguishes measurements within 90 days, one year and
  two years. These are display/selection bands, not a claim that groundwater
  changes on an hourly cadence.
- **QA/empty policy:** The station index, API result and final feature set each
  have minimum count checks; the API and output thresholds remain 300 sites.
  Every 60-site outer chunk must finish as usable data or a valid empty response,
  and valid-empty chunks still fail publication when the aggregate API minimum
  is not met. Comparable healthy July 25, July 27 and July 29, 2026 runs
  completed all 38 outer chunks, supporting the 100% chunk-completeness rule.
  After one primary client attempt, the direct fallback retries only transport
  errors and HTTP 408, 429, 500, 502, 503 and 504, using at most three direct
  attempts with bounded exponential backoff, jitter and capped `Retry-After`.
  HTTP 4xx responses other than 408 and 429, malformed payloads and schema
  mismatches are not retried. Three
  consecutive terminal chunk failures stop further requests and record the
  remaining chunks as not attempted. Logs aggregate structured, sanitized
  request outcomes and parser/filter counts. Optional index fallback does not
  remove the API minimum or all-chunk-completeness gates. The GeoJSON and summary
  are staged, validated as one prospective product set, and promoted with
  rollback if either replacement fails.
- **Attribution:** USGS Water Data; values are measurements, not storage
  calculations.
- **Known gaps:** No manifest/schema version; candidate-index and optional
  history ownership cross repository boundaries.

## 10. SCAN soil moisture

- **Purpose:** Latest USDA NRCS SCAN soil-moisture values by depth with
  current-water-year traces and historical context.
- **Workflow:** [`.github/workflows/build-scan-soil-moisture-latest.yml`](../.github/workflows/build-scan-soil-moisture-latest.yml).
- **Producer:** [`scripts/build_scan_soil_moisture_latest.R`](../scripts/build_scan_soil_moisture_latest.R).
- **Hosted entry:** [`scripts/run_scan_operational.R`](../scripts/run_scan_operational.R)
  calls the producer after admission and native Linux qualification. Standing
  manual refresh and both scheduled triggers share the same completed-day
  cutoff, spending record and five-file predecessor. See the SCAN operations section.
- **Source:** USDA NRCS AWDB.
- **Scheduled writer-managed outputs:** Latest GeoJSON, latest summary,
  current-WY trace, trace summary, and depth style.
- **Consumer/operations roles:** Latest GeoJSON, summary, and trace are
  canonical consumer products; trace summary is producer/QA metadata; depth
  style is consumer context.
- **Separately managed context:** `scan_sms_monthly_context.csv` contains actual
  monthly observations and historical monthly statistics. BRIM preprocessing and
  a separate release supply this file, water-day percentiles and prior-WY fallback
  traces. The five-file writer advances the daily trace independently.
- **Format/domain/CRS:** Station GeoJSON plus CSV context; longitude/latitude.
- **Principal units:** volumetric soil moisture percent, depth in inches,
  elevation in feet.
- **Time model:** Observation UTC/Pacific, observation date/age, water year and
  feed build time.
- **Source cutoff:** Both SCAN summaries add `source_cutoff_date`, the validated
  retained-date ceiling. This is distinct from generation time and observed
  trace first/last dates; missing source days are not synthesized.
- **Freshness:** Current status is expressed in product fields and BRIM
  presentation; no formal common manifest threshold exists.
- **QA/empty policy:** Endpoint preflight, canary requests, retry behavior,
  parsed-row checks and a minimum station count protect publication.
- **Attribution:** USDA NRCS AWDB/SCAN.
- **Pages integrity** — `scan_soil_moisture_release.json` binds the five final
  files, including depth style, plus the summary water year, start, cutoff
  and build time. Static context retains separate ownership and provenance.
  The record can be absent before the first new publication or certification.

## 11. Snow-pillow SWE

- **Purpose:** Latest snow-water equivalent and snow depth with current-WY and
  historical station context.
- **Workflow:** [`.github/workflows/build-snow-pillow-latest.yml`](../.github/workflows/build-snow-pillow-latest.yml).
- **Producer:** [`scripts/build_snow_pillow_latest.R`](../scripts/build_snow_pillow_latest.R).
- **Sources:** USDA NRCS AWDB/SNOTEL and CDEC snow sensors.
- **Pages integrity** — `snow_pillow_release.json` binds the four final files
  and both included provider states after reconciliation. The summary fetch
  interval and build time describe the combined product. Carried data retain
  their own dates. Initial availability follows the same rule as SCAN.
- **Standing operation** — The two-slot release requires `SWE_PROVIDER_CLEARANCE`
  bound to `slots-v1/first-Pacific-date/reviewed-source-SHA/last-good-product-SHA/after-settled-run-ID`.
  Native, App and ordinary manual starts share one acquisition per slot.
  Verify the four-file predecessor and authenticated spending before setup.
  An unresolved charge blocks further spending.
- **Source release:** Run `python3 -B scripts/snow_pillow_daily_gate.py review-checkpoint`
  with read access to the repository and the incumbent main history available locally.
  Before replacing authority, reconcile under the incumbent source, verify the
  returned four-file generation, provider state and terminal run, and fence
  the transition. Recheck those bindings at installation. Begin on a later
  Pacific day. The owner approves the successor source and standing clearance.
  Review the three NRCS preparation workflows together at a coordinated
  release. Bind standing SWE to the integrated source that contains those
  reviewed workflows. Queued first attempts may wait under the shared
  preparation lock. Active acquisitions still exclude a competing preparation.
  Authenticate prior CDEC terminal evidence against a complete reviewed
  release, including the producer-specific transport and controller source.
  Preserve the release receipt and the original operational evidence.
- **History and admission:** Successors check consecutive first attempts back
  to the last authenticated delivery or the explicit settlement. Successful
  publisher job metadata binds the read-back Git generation and authority digest.
  A checked no-change result consumes its slot. Failure ledgers and provider
  dispositions still require independent authentication. Generation artifacts
  remain available for 35 days as evidence. Admission reads the authenticated
  publisher step and Git product history for a delivery. It no longer reads the
  SWE406 artifact or accepts finite terms, numeric bootstrap grants, or historical
  generation-receipt overrides. Exact failed-transfer receipts and provider
  dispositions remain necessary for unsettled spending after the checkpoint.
- **Timing** — Event creation fixes the Pacific slot. The 23:07 opening
  queries its provisional date. The next 07:07 opening checks that date again.
  Each closes at the next opening. Require more than 80 minutes at start,
  50 before acquisition and 20 before publication. Preserve the two-start
  civil-date limit, completed-day coverage, water-year boundaries and
  `SCAN_PROVIDER_HOLD` check described in [operations](PUBLISHING_AND_OPERATIONS.md).
- **Coordination and revocation:** Serialize SWE preparation. Before acquisition,
  inspect actual SWE, SCAN, SNOTEL SMS and CDEC reservoir preparation jobs.
  A completed preparation may publish independently. If an active-run listing
  has inconsistent counts or moving rows, SWE may repeat the entire check once
  within 45 seconds and only with sufficient job and release time. An incomplete
  second inventory, excessive page, failed read or competing preparation blocks
  acquisition. This does not retry spending or history reads. A reservoir run on the
  reviewed transport can prepare independently. Both feeds claim the protected
  CDEC control record immediately before their first covered transfer.
  Disable SWE and clear the term to revoke it. Jobs recheck workflow enablement
  before acquisition and publication. Repository variables can be snapshotted
  at queue time. Keep the workflow disabled while reconciling outstanding SWE
  jobs and any already reserved transfers before replacement or re-enablement.
- **Failed SWE acquisitions:** The supervisor reserves before each transfer.
  After an incomplete CDEC response, independently valid NRCS data may advance
  with last-good CDEC observations. The trusted supervisor binds the four
  candidate hashes to the closed transfer ledger. Before candidate handoff, the
  controller records unresolved CDEC ownership and the original ledger on the
  protected ticket. Publication requires independent confirmation of that
  accounting. Future eligible NRCS-only preparation authenticates the durable
  record and native job attestations. Covered CDEC transfers remain blocked
  except for the following SWE rule when enabled.
- **Source-bound SWE continuation.** Under an active, source-bound
  `swe-recv-next-day-v1` grant, one otherwise admitted later SWE opportunity
  may claim the exact unresolved component directly. Require a verified
  clear origin, terminal accounting and publication, successful earlier
  transfers without restrictions, and one final CDEC receive failure with
  zero captured headers and no established status. The intended Pacific day
  must follow the failed slot day and the last civil date charged. Keep
  UNKNOWN and every charge. A second interruption without an authenticated
  release still requires reconciliation. The accepted risk is an unseen
  provider directive. This rule establishes neither consent nor expiry.
- **Other failures.**
  An ordinary failed build retains its ordered failure ledger for 35
  days. Incomplete bodies consume the full outstanding allowance. Only the
  independent terminal job graph, immutable artifact and applicable protected
  CDEC disposition can reconcile a spent day. Publication still requires the
  existing four-file validation and generation receipt. Missing evidence or
  unresolved provider directives hold affected acquisition. A retrospective owner decision
  for the December 4 incident requires the exact original ownership commit and
  its separately approved, append-only disposition.
- **Hosted transport:** Per run, allow up to 32 NRCS and 288 CDEC serial GETs,
  including retries and both fallback paths. The cumulative body budget is
  64 MiB with at most 4 MiB per GET. Libcurl 8.4 or newer enforces the
  size limit during transfer with automatic decompression disabled.
  Incomplete transfers retain their full byte reservation. Body counts
  exclude headers, TLS and native socket buffering.
  Redirects, HTTP 401/403/429, Retry-After and a response or aggregate
  byte limit violation
  stop the campaign. Exhausting one provider’s GET allowance ends only that
  provider’s attempt. Existing provider-specific QA and carry-forward rules
  determine whether the healthy provider can publish. Review actual accounting, main and Pages delivery at term close or on a refusal.
- **Scheduled writer-managed outputs:** Latest GeoJSON, latest summary,
  current-WY trace, and trace summary.
- **Consumer/operations roles:** Latest GeoJSON, summary, and trace are
  canonical consumer products; trace summary is producer/QA metadata.
- **Static/manual context:** `snow_pillow_swe_monthly_context.csv` combines
  observed monthly SWE with historical monthly statistics. BRIM preprocessing
  and a separate release supply it, water-day percentiles, prior-WY fallback
  traces and normal medians. The four-file writer advances the daily trace.
- **Format/domain/CRS:** Station GeoJSON plus CSV context in
  longitude/latitude.
- **Principal units:** SWE and snow depth in inches; age in days.
- **Time model:** Latest SWE/snow-depth dates, water day/year, provider fetch
  window and Pacific feed build time.
- **Freshness:** BRIM classifies 0–2 days as fresh, 3–7 as recent, 8–21 as
  stale, and more than 21 days as very stale.
- **Fallback:** CDEC adjusted SWE element 82 is preferred; element 3 may fill a
  limited recent tail or act as current-WY fallback. Historical context remains
  conceptually distinct. At the provider-family level, if exactly one of AWDB
  or CDEC fails retrieval or provider QA, the producer refreshes the healthy
  provider and carries forward the failed provider's validated prior latest and
  trace rows unchanged.
- **QA/empty policy:** AWDB and CDEC are attempted and validated independently.
  Provider row/site minimums, required fields, identifiers, dates, SWE bounds,
  AWDB depth coverage, CDEC source selection, duplicate protection, and combined
  latest/trace checks stop unusable publication. Both-provider failure, or one
  provider failure without a valid four-file prior product set and valid prior
  rows for that provider, stops without replacing any output.
- **Provider-completeness baseline and gates:** A read-only audit of 20 recent
  successful tracked products from July 18–25, 2026 found the following normal
  current-WY coverage:

  - NRCS/SNOTEL indexed 175 stations and observed 164 (93.71%) in every
    product. Expected station-days ranged from 50,925 to 52,150; valid SWE rows
    ranged from 47,493 to 48,674, or 92.92%–93.33%.
  - CDEC indexed 129 stations and observed 123 (95.35%) in every product.
    Expected station-days ranged from 37,539 to 38,442; valid SWE rows ranged
    from 33,876 to 34,675, or 89.93%–90.26%.

  The default NRCS gates require at least 90% of indexed stations and 90% of
  expected station-days. The default CDEC gates require at least 92% of indexed
  stations and 85% of expected station-days. Expected station-days are indexed
  stations multiplied by completed Pacific days in the requested window,
  with a one-day minimum. These gates apply to fresh observations. For
  a retained provider, check the included counts from the accepted
  predecessor, including when it was already partial. Preserve every
  retained observation, gap and row-level source clock. The thresholds
  leave 2.92–4.93 percentage points below the observed healthy row minima and
  3.35–3.71 points below the observed healthy station fractions, while responses
  near 20% fail both gates.
- **Completeness overrides:** Fraction overrides
  `SNOW_PILLOW_QA_MIN_SNOTEL_STATION_FRACTION`,
  `SNOW_PILLOW_QA_MIN_SNOTEL_ROW_FRACTION`,
  `SNOW_PILLOW_QA_MIN_CDEC_STATION_FRACTION`, and
  `SNOW_PILLOW_QA_MIN_CDEC_ROW_FRACTION` must be finite, greater than zero, at
  most one, and no lower than the defaults. Existing absolute provider row/site
  overrides must be positive whole numbers, may not fall below the derived
  fraction gate, and may not exceed the indexed-station or expected-station-day
  maximum. Invalid or protection-weakening overrides stop the build.
- **Refresh metadata and timestamps:** The latest and trace summaries contain an
  additive `refresh` object describing full/partial mode, provider fetch and QA
  state, refreshed/carried-forward actions and row/site counts. Carried-forward
  station and trace rows retain their prior observation, source, value and
  row-level build/fetch fields; they are not restamped as new observations.
- **Local replacement:** All four writer-managed outputs are constructed and
  validated in a staging directory before complete-set replacement is attempted.
- **Attribution:** USDA NRCS and California DWR/CDEC.
- **Known gaps:** Split static-context ownership, no manifest/schema version,
  no common provenance/checksum envelope, and no filesystem primitive that can
  atomically rename four paths in one operation; replacement retains backups and
  restores already-promoted members if a later promotion fails.

## 12. Major water-supply basin forecasts

- **Purpose:** Direct CNRFC water-year and April-July seasonal forecast values
  for BRIM's 15 reviewed major FNF basin watersheds and three water-supply
  indices, plus direct short-range accumulated-volume forecasts for the 15
  individual major basins. The feed carries no polygon or other geometry.
- **Workflow:** [`.github/workflows/build-major-water-supply-basin-forecasts.yml`](../.github/workflows/build-major-water-supply-basin-forecasts.yml).
- **Producer:** [`scripts/build_major_water_supply_basin_forecasts.R`](../scripts/build_major_water_supply_basin_forecasts.R),
  with source/parser helpers in
  [`scripts/cnrfc_major_water_supply_basin_forecast_helpers.R`](../scripts/cnrfc_major_water_supply_basin_forecast_helpers.R)
  and schema, state, freshness and publication policy in
  [`scripts/cnrfc_major_water_supply_basin_forecast_state.R`](../scripts/cnrfc_major_water_supply_basin_forecast_state.R).
- **Reviewed source roster:**
  [`data/input/cnrfc_major_water_supply_basin_forecast_sources.csv`](../data/input/cnrfc_major_water_supply_basin_forecast_sources.csv)
  contains 51 enabled identities. Durable identity combines RFC, five-character
  NWS LID and product type: 15 `CNRFC:<LID>:WY_FNF` records, direct
  `CNRFC:SACC0:WY_INDEX`, `CNRFC:VNSC0:WY_INDEX` and
  `CNRFC:MLIC0:WY_INDEX` records, 15
  `CNRFC:<LID>:10D_VOLUME_ACCUM` records with product type
  `ten_day_streamflow_volume_accumulation`, and 18
  `CNRFC:<LID>:APR_JUL_VOLUME` records with product type
  `april_july_streamflow_volume_forecast`. Product 2 is intentionally absent
  for the three index LIDs and generalized Colorado geometries. The roster
  retains the reviewed selection provenance: the 15
  `fnf_forecast_watershed`/`major_basin` rows and three
  `fnf_index_watershed`/`index` rows; it does not contain geometry.
- **Source:** Each water-year record is retrieved from its official CNRFC
  `ensembleProduct.php?id=<LID>&prodID=9` page. Those server-rendered pages carry
  the labeled `Median Forecast`, `% of Mean`, `% of Median`, `Issuance Time` and
  water-year context needed by the product. The official bulk AWIPS products do
  not supply the complete percent-of-median contract and are not used as a
  substitute. Each short-range record uses the matching official `prodID=2`
  page and its `Tabular 10-Day Streamflow Volume Accumulation` table. Each
  April-July record cross-checks the official `prodID=7` headline against the
  matching water-year tabular page.
- **Direct-source rule:** Forecast volume, units, percent of mean and percent of
  median are copied from the matching labeled page values. The producer does not
  calculate normals, percentages, basin sums, index values or any hydrologic
  forecast arithmetic. Product-2 values come directly from the third, fifth and
  tenth ordered `50% (Median)` cells and the third and fifth ordered `CNRFC
  Deterministic Forecast` cells. The producer does not derive daily or
  incremental values, accumulate flow rates, read ensemble members, or infer a
  deterministic Day 10. The three indices are requested from their own product-9
  pages. Product-7 `forecast_volume`, `percent_average`, `percent_median` and
  `normal_average_volume` are copied from source labels. `percent_average` is
  the legacy wire key representing percent of mean; `normal_average_volume` is
  the legacy wire key representing mean reference volume. The headline's direct
  `Percent of Mean` value is cross-checked against the tabular percent-of-mean
  value, while the separate headline `Percent of Median` value is retained as
  `percent_median`. The producer does not calculate a percentage, mean reference
  volume or forecast volume.
- **Canonical output:**
  `docs/data/major_water_supply_basin_forecasts.json`. An accepted scheduled
  writer run creates the path when absent and otherwise promotes only a complete
  validated candidate.
- **Format and schema:** Geometry-free JSON schema version `1.0` with
  `product_id: "major_water_supply_basin_forecasts"`, stable
  `roster_version: "cnrfc-major-water-supply-v1.1.0"`, `generated_at`,
  `publication_mode`, exact expected/actual record counts, a reconciled
  `source_summary`, independent `family_health`, operational notices, and 51
  deterministically ordered `records`.
  Adding the direct Product-7 `percent_median` metric is an additive schema-1
  change: forecast keys, record count and roster order are unchanged, so neither
  version advances. The reader upgrades a legacy schema-1 prior that lacks only
  this field to an explicit null/unavailable metric in memory before validation;
  every newly built Product-7 record must use the complete four-metric shape.
  Product-9 records set `forecast_statistic: "median"` because the source label
  is `Median Forecast`; `forecast_volume` must not be reinterpreted as another
  ensemble statistic. Product-2 records carry
  `day_3_median_volume`/`day_3_median_valid_date`, Day 5 and Day 10 median pairs,
  Day 3 and Day 5 deterministic pairs, `normalized_units`, exact `source_units`,
  `source_data_updated_at` and optional separate `forecast_issued_at`. They never
  carry a deterministic Day 10 field. Product-2 values displayed by CNRFC to
  one decimal place are rounded to one decimal place before numeric JSON
  serialization. Product-7 records set
  `forecast_statistic: "50_percent_exceedance"`,
  `forecast_period: "April-July"`, `normalized_units: "kaf"`, exact
  `source_units`, and direct
  `forecast_volume`, `percent_average`, `percent_median` and
  `normal_average_volume`. Product-7 primary-metric order in records and exact
  `metric_state` key order is `forecast_volume`, `percent_average`,
  `percent_median`, `normal_average_volume`. Records
  preserve `last_successful_retrieval_at` separately
  from `last_attempt_at`; source issue/update times remain the forecast-time
  authority. Missing numerics use JSON null, never a substituted zero. Git
  commit time and Pages availability remain publication times outside the payload.
- **Product-2 table validation and units:** The parser requires one product-2
  identity label, one usable accumulated-volume table, exactly ten ordered date
  columns, one semantic `50% (Median)` row, at most one semantic deterministic
  row, and recognizable units. It preserves the exact heading units and maps
  only the reviewed `1000s of Acre-Feet`, `1000s Acre-Feet`, `1000s of Ac-Ft`
  and `1000s Ac-Ft` labels to `kaf`. Date fields come from the ordered table
  headings; `source_data_updated_at`, or `forecast_issued_at` only as a fallback,
  anchors the omitted year. Construction permits at most one unambiguous
  calendar-year rollover and never uses retrieval/current date. Median cumulative values and the
  deterministic Day 3/Day 5 pair may not decrease by more than the 0.1-kaf
  source-display rounding tolerance. Numeric zero remains valid.
- **Product-7 validation:** The semantic parser requires one matching product-7
  identity, one headline `Median Forecast` with its directly published volume,
  `Percent of Mean` and `Percent of Median`, one tabular seasonal-trend table,
  and one ordered `50% Exceed` row. It associates the latest ordered
  forecast-date column with the source issue, mean reference volume and forecast
  volume, then
  cross-checks headline and tabular 50%-exceedance volumes within the 0.05-kaf
  source-display rounding tolerance and headline `Percent of Mean` against
  the tabular percent-of-mean value. The direct median percentage is not derived
  or substituted for the mean reference volume. Parser/signature identity
  `cnrfc_prod7_semantic_v2` binds all three headline values. Duplicate
  labels/tables, wrong identities, unrecognized units, malformed numbers or
  material conflicts fail validation. A recognized unavailable page produces
  an explicit unavailable structural record; an explicitly missing median
  percentage produces a null unavailable metric state without becoming zero.
- **Metric and record state:** Every displayable number has a same-name entry in
  `metric_state` with `status`, `value_origin`, both source-time slots,
  `valid_through`, `stale_since`, `map_eligible`, `popup_eligible` and
  `missing_reason`. Metric statuses are `current`, `source_stale`,
  `stale_last_known_good`, `expired`, `unavailable` and `failed_no_data`;
  origins are `current_source`, `last_known_good` and `none`. Only a validated
  `current` number is map eligible. Stale/LKG/expired numbers remain eligible for
  a clearly labeled popup, while null metrics are eligible for neither.
  Record status is derived from those metric states and may be `current`,
  `current_partial`, `source_stale`, `stale_last_known_good`, `expired`,
  `unavailable` or `failed_no_data`.
- **Freshness and expiry:** Product 9 uses `forecast_issued_at`: it becomes
  source-stale after the configurable 72-hour starting threshold and expires
  after the configurable 168-hour/seven-day threshold. A mismatched Pacific
  water year is also source-stale until hard expiry. Product 2 uses
  `source_data_updated_at`, falling back only to `forecast_issued_at`; it becomes
  source-stale after the configurable 36-hour starting threshold. Each product-2
  metric expires at the first Pacific midnight after its actual table valid
  date. Product 7 independently becomes source-stale 36 hours after
  `forecast_issued_at` and every seasonal metric expires at August 1 00:00
  America/Los_Angeles for its water year. Product-7 season state is active from
  October through July; a valid explicit no-current-issue response may seed an
  out-of-season unavailable structural record. Retrieval/build time never
  extends source freshness or a horizon.
- **Attempt taxonomy:** `attempt_outcome` is `success`, `source_unavailable`,
  `fetch_failed`, `parse_failed` or `validation_failed`; `failure_stage` is null
  for success and otherwise `source`, `fetch`, `parse` or `validate`.
  `unavailable` is reserved for source-confirmed missing values. Transport/HTTP
  failures are fetch failures, unrecognized HTML is a parse failure, and
  recognized semantic/unit/cumulative/source-time failures are validation
  failures. Diagnostics bound error text and preserve the exact stage.
- **Bootstrap and steady state:** With no valid prior payload, bootstrap requires
  all 15 FNF records, all three direct index records, complete median coverage
  for the 14 currently expected-available product-2 basins, and explicit
  source-confirmed product-2 unavailability for MHBC1. Missing deterministic
  rows reduce separately reported deterministic coverage but do not fail a
  valid median bootstrap. Bootstrap also requires all four direct metrics for
  all 18 product-7 records to be valid current/source-stale seasonal data while
  the family is active, or explicit source-confirmed unavailability while it is
  out of season. With a
  valid prior payload, every attempt constructs and validates all 51 structural
  records. Families merge independently and
  outages publish honest last-known-good, expired, unavailable or
  failed-no-data states; ordinary current-success counts are health signals, not
  steady-state blockers. Only roster/schema/serialization/staged-validation or
  other structural failure preserves the prior bytes without replacement.
- **Family health:** `family_health` contains separate summaries for
  `water_year_fnf`, `water_year_index` and
  `ten_day_streamflow_volume_accumulation`, and
  `april_july_streamflow_volume_forecast`, including expected structural and
  available counts, every record-status count, successful/failed attempts and
  `healthy`, `degraded`, `outage_using_last_known_good` or `unusable` health.
  Product 2 reports median and deterministic success coverage separately;
  product 7 reports `season_state`; valid new MHBC1 product-2 data emits a
  roster-availability notice.
- **No-op behavior:** An unchanged successful source issue/signature/value/state
  retains its prior `last_successful_retrieval_at` and `last_attempt_at`.
  Repeated identical outages also retain the canonical attempt time; current QA
  still reports the latest check. `generated_at` changes only when a substantive
  payload is promoted. Source issue, value, signature, status, outcome, failure,
  stale and expiry transitions are substantive.
- **Schedule:** GitHub Actions uses the native IANA timezone schedule
  `56 10,16 * * *` with `America/Los_Angeles`, so the two daily runs are intended
  for 10:56 AM and 4:56 PM Pacific through DST changes. There is no runtime
  exact-minute guard; delayed starts still run. Each run records a stable
  Pacific logical slot (`YYYY-MM-DD-AM` or `YYYY-MM-DD-PM`).
  Product 2 may update more frequently during storms; a faster cadence is a
  future reviewed decision and is not implemented here.
- **Manual execution:** `workflow_dispatch` defaults to a runner-temporary dry
  run. A feature-branch dispatch cannot publish. An explicit publish input is
  honored only on `main`; scheduled publication also runs only from the selected
  `main` branch tip. Read-only preparation may overlap other writers; only the
  shared `brim-live-main-publish` job is serialized. Exact-path staging, normal
  non-force push and branch-advance rejection remain in force. An official manual
  dispatch still requires maintainer approval under the operations runbook.
- **Fixtures:** Focused excerpts and fuller sanitized representative pages under
  `tests/fixtures/cnrfc_forecasts/` cover product-9 basin/index, product-2 normal
  and explicit unavailability, product-7 basin/index and explicit unavailability,
  an HTTP-200 maintenance page, plus missing, zero, duplicate, malformed,
  mismatch, rollover, unit and source-time adversarial cases.
  Refresh a fixture only after reviewing
  the corresponding official page. Retain only the source identity and semantic
  labels, issue/update time, ordered headers and necessary source values; remove
  unrelated navigation, chart series and personal/local details. Then rerun
  both CNRFC test files. Never derive fixture values through arithmetic.
- **Browser relationship:** The separate BRIM implementation owns the reviewed
  static polygons and joins by `forecast_key`. The live feed owns values and
  status only. The browser must not infer a polygon from the feed or join by LID
  alone. Individual major-basin modes may expose water-year percent of median or
  mean; median accumulated volume through Day 3, 5 or 10; and deterministic
  accumulated volume through Day 3 or 5. Index and generalized Colorado
  polygons remain neutral/unavailable for the product-2 modes. Labels must say
  cumulative accumulated volume, show units and link to the record's product-2
  source as `CNRFC 10-day accumulated-volume forecast`; raw kaf must not be
  described as percent of mean or normalized storm intensity. Product-7 and the
  separate CBRFC GLDA3 April-July record are comparable seasonal-volume sources
  for a California-Colorado supply comparison; the CBRFC water-year record is a
  distinct period. Source-specific periods and mean/median terminology must remain
  visible. Consumer polygons are reviewed display
  geometry, not exact RFC model-basin geometry.

## 13. CBRFC Colorado River water-supply forecasts

- **Purpose and boundary:** Three independent official CBRFC forecast records:
  two existing GLDA3 Lake Powell/Glen Canyon Dam records and one LKSA3 Lake Mead
  local-intervening monthly series. They remain in a separate payload, source
  adapters, family-health entries and publication transaction from the
  51-record CNRFC product. A direct total Lake Mead unregulated-inflow record is
  not included: the reviewed official `LKSA3` structured water-supply request
  currently returns literal `false`, the Lower Colorado list returns no matching
  row, and the public graph contains no direct value. The producer must never
  replace that missing product with Powell-plus-local arithmetic, releases,
  storage changes or other operational values. No geometry or coordinates are
  included.
- **Workflow and producer:**
  [`.github/workflows/build-cbrfc-major-water-supply-forecasts.yml`](../.github/workflows/build-cbrfc-major-water-supply-forecasts.yml)
  calls
  [`scripts/build_cbrfc_major_water_supply_forecasts.R`](../scripts/build_cbrfc_major_water_supply_forecasts.R),
  with parsing in
  [`scripts/cbrfc_major_water_supply_forecast_helpers.R`](../scripts/cbrfc_major_water_supply_forecast_helpers.R)
  and state/publication policy in
  [`scripts/cbrfc_major_water_supply_forecast_state.R`](../scripts/cbrfc_major_water_supply_forecast_state.R).
- **Roster and identities:**
  [`data/input/cbrfc_major_water_supply_forecast_sources.csv`](../data/input/cbrfc_major_water_supply_forecast_sources.csv)
  contains exactly three ordered records: `CBRFC:GLDA3:APR_JUL_WSUP`, product type
  `april_july_water_supply_forecast`, period `Apr 1-Jul 31`; and
  `CBRFC:GLDA3:WATER_YEAR_INFLOW`, product type
  `water_year_unregulated_inflow_forecast`, period `Water Year`; followed by
  `CBRFC:LKSA3:LOCAL_INTERVENING_MONTHLY`, product type
  `lake_mead_local_intervening_monthly_forecast`, period `MONTHLY OUTLOOKS`.
  The GLDA3 records preserve forecast type `Unregulated` and exact source units
  `kaf`. The LKSA3 series preserves exact source labels `ESP 50% EXCEEDANCE`,
  `%Med` and `KAF`, normalized units `kaf`, and identifier `LKSA3 QCMPLCM`.
- **April-July official source strategy:** The authoritative structured point endpoint is
  `espgraph_data_hc.py?id=GLDA3&year=<WY>`. Only official `offdate`, `off50`,
  `offpavg` and `offpmed` fields supply public values. Daily `esp*` guidance and
  a response `dateline` are never substitutes or publication triggers. The
  official list CSV is a secondary QA cross-check: an absent GLDA3 row is
  accepted when the newer point issue is valid, while duplicate or conflicting
  rows fail validation. The human graph page is retained as `source_url`. The
  server-rendered Lake Powell dashboard is also checked for direct Apr-Jul
  forecast-volume and percent-of-mean agreement. Comparison uses half of the
  dashboard's displayed unit as rounding tolerance (for the current integer display, 0.5
  kaf and 0.5 percentage point). A missing, unparseable or older dashboard is an
  operational notice and does not replace a newer complete point record; a
  material same-issue disagreement fails validation. The dashboard HTML exposes
  the table directly and no separate public backend request was identified, so
  it is an official secondary representation, not a demonstrated independent
  measurement source.
- **Water-year official source strategy:** The authoritative CBRFC Upper
  Colorado situational-awareness page is parsed by exact Lake Powell heading,
  ordered table headers and the unique semantic row label `Water Year`. Only its
  directly published forecast-volume and percent-of-mean cells become public
  values. `Obs to Date` is structurally validated but is neither published nor included in the
  semantic signature. The dashboard is both the numerical retrieval and the
  human-facing summary for this record; therefore its summary relationship is
  explicitly non-independent.
  No percent-of-median field is calculated, inferred or exposed because this
  water-year source does not directly provide one.
- **Lake Mead Local official source strategy:** The CBRFC special-products page
  links the current `lakemead.txt` text/CSV product and its dated archive. The
  semantic parser requires the CBRFC issuer, `MONTHLY OUTLOOKS`, date-precision
  issue, exact units/statistic heading, exact ordered six-column header, one
  `LKSA3 QCMPLCM` identity line and exactly 12 consecutive monthly rows starting
  in the issue month. The record contains an ordered `monthly_forecasts` array;
  each item has source `YYYY-MM`, direct volume, direct `%Med`, exact statistic
  and percentage labels, month validity and metric state. It publishes no annual
  or seasonal sum and does not treat the separate calculated-observation or
  historical-mean sections as forecast values. The source identifies the
  first row as the issue month but provides no separate selected active-month
  flag, so consumers select an explicit `forecast_month`.
- **Reviewed source-date correction:** The official July 1, 2026 product
  publishes July-December 2026, then January **2026**, followed by
  February-June 2027. Override
  `CBRFC_LKSA3_LOCAL_JANUARY_ROLLOVER_2026` changes only that raw January label
  to `2027-01`, and only for this exact product/issue/12-row structure. The
  immediately preceding official June 1 archive at
  `espaz_lml/wy26/lakemead.060126.csv` independently confirms January 2027.
  Every item preserves its raw label and explicit applied/ID/reason/evidence/
  prior-issue provenance. More than one bad year, wrong month order, missing or
  duplicate rows, absent/ambiguous prior confirmation, or any other semantic
  drift remains `validation_failed`; volumes, percentages, units, issue date and
  row order are never changed. A top-level operational notice reports the
  correction.
- **Popup source-link roles:** Every record carries reviewed, nonempty
  `source_url`, `retrieval_url`, `summary_url` and `archive_url` roles. GLDA3
  year-specific graph/point URLs are filled from the validated source water year,
  not runner time. LKSA3 uses the current official text as both human product and
  retrieval source, the special-products page as summary, and the official
  archive. Reclamation reservoir-operations links are outside this forecast
  contract.
- **Canonical output and contract:**
  `docs/data/cbrfc_major_water_supply_forecasts.json`, absent until the first
  accepted writer run. Geometry-free schema `1.0`, product ID
  `cbrfc_major_water_supply_forecasts`, roster version
  `cbrfc-colorado-river-v1.3.0`, exact three-record count, separate
  `april_july_water_supply_forecast` and
  `water_year_unregulated_inflow_forecast` families plus
  `lake_mead_local_intervening_monthly_forecast`, aggregate source summary and
  independent record state. Both GLDA3 records directly publish
  `forecast_volume`, exact `source_units`, normalized `kaf`, `percent_average`,
  `forecast_issue_date`, `source_time_precision: "date"`,
  `source_normal_term: "average"`, period, water year, forecast type, URLs,
  signature, diagnostics, role-labeled official URLs, attempt/failure fields and
  metric-level state. Top-level `operational_notices` exposes summary-crosscheck
  limitations and reviewed source corrections. The
  April-July record additionally publishes direct `percent_median` and
  `forecast_statistic: "50_percent_exceedance"`; the water-year record uses
  `forecast_statistic: "official_full_forecast"` and has no `percent_median`
  key. Neither record fabricates an issue timestamp or calculates a value.
  The LKSA3 record instead publishes the ordered monthly array and its own
  source/retrieval/summary/archive URLs; it has no
  record-level aggregate volume or percentage.
- **Sentinels and validation:** For April-July, blank `offdate` plus zero
  official values means source-unavailable, while a dated zero is valid. For
  water year, a wholly blank/sentinel row is source-unavailable; partial
  missing values, malformed cells, duplicate headings/tables/rows or semantic
  drift fail validation. Both adapters reject wrong identity/year/units/type or
  period, negative/nonfinite values, oversized responses and backward source
  dates. Missing `off*` fields never fall back to `esp*` guidance.
  LKSA3 additionally rejects missing/duplicate months, unreviewed month/year rollover,
  unknown units/statistics, malformed percentages and an ambiguous source
  identifier. A dated numeric zero is valid.
- **Freshness and expiry:** The two GLDA3 monthly official sources use a reviewed
  threshold of 40 calendar days after date-precision
  `forecast_issue_date`. April-July metrics expire at August 1 00:00
  America/Los_Angeles for the forecast water year; water-year metrics remain
  valid through September 30 and expire at October 1 00:00. Retrieval time does
  not extend either window. LKSA3 has its own configurable 40-calendar-day
  threshold, reviewed from the current archive's approximately monthly issue
  cadence; historical archive years may also contain mid-month issues. Each
  monthly item is `not_yet_valid` before its month-start Pacific midnight,
  becomes map eligible only during its own month while the source remains
  current, and expires at the next month-start. Future and expired values remain
  popup provenance but are not map eligible.
  The monthly series is year-round; there is no inherited August 1 or October 1
  record expiry. Unchanged official date/value/signature/state is a semantic
  no-op even when retrieval-only, Paria, calculated-observation or historical
  context changes.
- **Bootstrap and steady state:** Each family is fetched, parsed, validated and
  reconciled independently. Bootstrap may establish the payload when any
  official family succeeds; other records remain honest `failed_no_data` or
  source-unavailable structural records. If no family establishes data,
  bootstrap fails unless every inactive family is explicitly unavailable and no
  active family remains unestablished. With a valid prior, one family may advance
  while the others retain only their own validated provenance as current,
  source-stale, last-known-good, expired, unavailable or failed-no-data. Unsafe
  three-record structure/schema/serialization/staging retains prior CBRFC bytes;
  no CBRFC outcome modifies CNRFC bytes.
- **Observed-to-date decision:** The dashboard's two observed-to-date volumes
  remain available through `summary_url` but are deferred from the first-release
  payload. No separate structured source or independent timestamp was found,
  and they are not forecast metrics or publication triggers.
- **Final total-Lake-Mead check:** The Special Forecast Products page, Lake
  Powell and Arizona/Lower Colorado dashboards, reservoir listings, current
  Lake Mead Local product/archive, and direct `LKSA3` structured request were
  reviewed on July 31, 2026. The structured request still returns literal
  `false`; the other sources provide local flow, Powell inflow, or reservoir
  conditions but no direct dated total-Lake-Mead period/volume/statistic/unit
  contract. The fourth record remains deferred.
- **Schedule and publication:** Native `America/Los_Angeles` schedule
  `14 8 * * *` checks once daily at 08:14 Pacific, separate from CNRFC's two
  daily runs and from the existing minute marks in this repository. Manual runs
  default to temporary dry run; feature branches cannot publish; scheduled or
  explicitly requested publication is restricted to selected `main` tip. The
  workflow prepares its run-local candidate under read-only permissions and may
  overlap other preparation jobs. Its `publish-to-main` job uses the shared
  non-cancelling `brim-live-main-publish` group, exact-path staging, normal
  non-force push and branch-advance rejection.
- **Comparison and display semantics:** The CBRFC April-July record and CNRFC product 7 both
  provide direct seasonal 50%-exceedance volumes in kaf. The independent CBRFC
  water-year record is a directly published full-forecast volume, not a renamed
  April-July value. The LKSA3 monthly series is local flow below Glen Canyon Dam
  and is neither GLDA3 inflow nor total inflow above Lake Mead. BRIM may compare
  these only with official period, statistic, issue precision and mean/median
  terminology visible. Suggested future context is HUC2 14 for Powell and an
  optional outline-only HUC2 14+15 view with no values. HUC2 15 is not a
  defensible local-intervening forecast polygon because it extends below Lake
  Mead and includes unrelated drainage. Prefer a reviewed generalized outline
  assembled from official CBRFC Lake Mead Local basin/segment boundaries or
  reviewed USGS WBD subbasins below Glen Canyon and above Lake Mead. If a direct
  total product becomes available later, its contributing area contains the
  Powell area; use mutually exclusive thematic modes rather than overlapping
  fills. Consumer geometry remains generalized display context, never exact RFC
  forecast-basin geometry.

## 14. Winter Storm Levels

- **Purpose:** Browser-ready modeled snow-level contours for winter-storm
  operations across California, southern Oregon, Nevada, northwest Arizona, the
  lower Colorado corridor, and adjacent Pacific waters.
- **Workflow and producer:**
  [`.github/workflows/build-winter-storm-levels.yml`](../.github/workflows/build-winter-storm-levels.yml)
  calls [`scripts/build_winter_storm_levels.R`](../scripts/build_winter_storm_levels.R),
  with pure retrieval, contour, manifest, validation, and promotion helpers in
  [`scripts/winter_storm_levels_helpers.R`](../scripts/winter_storm_levels_helpers.R).
  The config is
  [`data/input/winter_storm_levels_config.csv`](../data/input/winter_storm_levels_config.csv).
- **Source and definition:** Deterministic `SNOWLVL` from NOAA/NWS/NCEP NBM
  CONUS Core. The controlling MDL/NWS definition is elevation where wet-bulb
  temperature reaches 0.5 degrees C. Source values are metres MSL and are
  converted to feet MSL. This is not the GFS/HRRR 0-degree-C freezing level.
- **Retrieval:** Exact anonymous byte ranges from the NOAA NBM Open Data bucket,
  identified through exact `.idx` records. NOMADS is recorded as the official
  alternative. The publisher requires all configured horizons from one
  00/06/12/18 UTC cycle.
- **Canonical entry point and rolling set:**
  `docs/data/winter-storm-levels/winter_storm_levels_manifest.json` and its
  relative targets beneath `docs/data/winter-storm-levels/nbm/snow-level/`.
  Steady public state contains two complete retained cycles and 82 targets.
  The legacy 11-lead state is accepted only by the one-time migration path;
  the next newer accepted cycle replaces it with one complete f240 cycle before
  ordinary two-cycle retention resumes.
  Target filenames include a short content-hash suffix so a same-cycle revision
  cannot overwrite bytes still referenced by an older manifest. Consumers must
  never select by directory listing or filename guessing.
- **Forecast targets:** Hour 1, then every six hours from 6 through 240,
  inclusive. This exact 41-lead set includes f054 and f066.
  Two cycles are retained after successful advancement; newest-cycle entries
  win when valid times overlap.
- **Format/domain/CRS:** Each target is a WGS84 GeoJSON FeatureCollection of
  LineStrings clipped exactly to `[-130, 30, -112, 44.5]`. The source is cropped
  with a larger configured buffer. Published contours are 0-20,000 feet MSL at
  1,000-foot intervals. The producer passes every native cell in the buffered
  source crop to `isoband::isolines()`, clips the resulting linework, transforms
  it to WGS84, and performs deterministic five-decimal coordinate cleanup. It
  does not resample the raster or apply vector simplification, filtering,
  smoothing, or topology repair in the active path. A component that collapses
  below two distinct serialized positions during coordinate cleanup is omitted
  and counted diagnostically. NBM values, contour elevations, source cycle,
  valid time, and forecast lead are unchanged. Only levels actually crossing
  the domain appear. Exact v1 treatment details are recorded in
  [WINTER_STORM_LEVELS.md](WINTER_STORM_LEVELS.md).
- **Feature contract:** Every feature carries stable product/source/parameter,
  snow-level definition, `level_ft_msl`, label/unit, source cycle, valid time,
  forecast lead, segment, and length properties. Retrieval/build/publication
  timestamps are not repeated on features.
- **Manifest contract:** Schema/contract version, accepted status, exact NOAA source
  attribution/definition/units, domain, contour settings, freshness thresholds,
  source cycle, retrieval/publication times, expected-versus-actual complete-set
  diagnostics, and target entries. Every target
  entry carries cycle/valid/validity-window/lead, exact retrieval and inventory
  provenance, relative path, media type, SHA-256, bytes, feature count, emitted
  levels, source-grid coverage/range, and output bounds.
- **Publication time:** Version 1 serializes `publication_time_utc: null`. The
  builder cannot know the later Git commit, push, or Pages deployment time;
  those remain external release evidence.
- **Freshness and expiry:** A target is active within three hours of its valid
  time. Cycle age is current through nine hours, delayed-but-usable through 15,
  stale-last-known-good through 24, and expired afterward. No active target also
  means expired. Consumers recompute status from source/valid times; retrieval,
  publication, commit, and Pages times do not extend validity.
- **NoData and below-ground interpretation:** GRIB NoData `9999` becomes
  missing. Finite zero and small negative source values remain valid input, but
  only nonnegative configured contours are published. The publisher does not
  terrain-mask or replace the NBM-derived field. Where terrain exceeds the
  snow-level height, consumers should explain the transition as at/near the
  surface rather than imply a useful below-ground level.
- **QA/failure policy:** All 41 inventories, exact record identity, range
  response, single-layer decode, metre unit, valid time, CRS, at least 95%
  finite source coverage, physical range, contour metadata/bounds, manifest
  paths/checksums/sizes, feature metadata, structurally valid nonempty linework,
  duplicate-free coordinates, geometry-derived lengths/bounds, complete horizon
  set, and unique cycle/valid identities must pass. Source unavailable, variable missing,
  fetch, decode, validation, and publication failure remain distinct. Any failure
  retains accepted bytes; new targets promote before a manifest-last atomic
  rename. Transient retries use bounded exponential backoff with jitter and a
  capped numeric `Retry-After`. Retrieval-time-only changes are
  semantic no-ops. Bootstrap requires one complete `current` cycle with an
  active target. After bootstrap, a genuinely newer cycle must strictly
  validate and retain the prior root cycle, producing exactly two complete
  cycles and 82 targets. Any malformed, unsafe, incomplete, missing,
  checksum-invalid, or uncopyable prior retention state fails the candidate.
- **Publication controls and schedule:** Manual dispatch defaults to a
  runner-temporary dry run, and feature branches cannot publish. Manual
  `publish: false` can diagnostically rebuild the currently discoverable cycle;
  explicit `publish: true` works only on `main` and uses the same newer-cycle
  guard as the schedule. For every 00/06/12/18 UTC NBM cycle, primary attempts
  run at +128 minutes (02:08/08:08/14:08/20:08) and fallbacks at +174 minutes
  (02:54/08:54/14:54/20:54). The inventory-only preflight reuses the producer's
  cycle discovery and 41-lead completeness semantics. It exits successfully
  without geospatial setup or a build when the newest nominal cycle is already
  canonical or a newer cycle is not complete. Unexpected inventory/source
  errors fail visibly; all guarded no-build outcomes leave the canonical LKG
  unchanged. Its read-only, run-local candidate preparation may overlap other
  writers; only `publish-to-main` is serialized through the shared
  `brim-live-main-publish` group and reconciles against fresh `main`.
- **Browser QA:** [`qa/winter_storm_levels/index.html`](../qa/winter_storm_levels/index.html)
  is a standalone nonproduction renderer with source/cycle/valid-time selection,
  stale/error display, labeling, optional comparison/overlay loading, and render
  timing. It is not private BRIM code or a canonical feed URL.
- **Attribution and caveats:** NOAA/NWS/NCEP/MDL NBM. Snow level is a modeled
  transition estimate, not surface precipitation type or accumulation. The
  1,000-foot line interval is not model precision. GFS/HRRR multiple freezing
  levels and CNRFC raster guidance remain research comparisons, not silent
  fallbacks. Detailed source evidence is in
  [WINTER_STORM_LEVELS.md](WINTER_STORM_LEVELS.md).

## NBM QPF publication implementation

`nbm_qpf` is a seeded public, manifest-selected product with an R-centric
complete-cycle candidate producer plus a bounded publication workflow and
product-specific Python validator/reconciler. The producer is
[`scripts/build_nbm_qpf_candidate.R`](../scripts/build_nbm_qpf_candidate.R),
with validation and transformation helpers in
[`scripts/nbm_qpf_helpers.R`](../scripts/nbm_qpf_helpers.R) and the locked
palette in
[`data/input/nbm_qpf_palette.csv`](../data/input/nbm_qpf_palette.csv).
The publication adapter is
[`scripts/nbm_qpf_publisher.py`](../scripts/nbm_qpf_publisher.py), and
[`.github/workflows/build-nbm-qpf.yml`](../.github/workflows/build-nbm-qpf.yml)
separates read-only preparation from the shared `brim-live-main-publish`
transaction.

The candidate requires exactly 40 deterministic NBM Core CONUS surface APCP
records from one 00/06/12/18 UTC cycle: native preceding-six-hour
accumulations ending every six hours from f006 through f240, inclusive. It
validates exact inventory and GRIB source/time/unit metadata,
refuses incomplete or mixed cycles, crops the native numeric source with a
two-cell buffer, bilinearly reprojects numeric millimetres to the fixed 720 by
733 EPSG:3857 grid over WGS84 `[-130, 30, -112, 44.5]`, converts to inches,
then writes the numeric representation before applying the global fixed
`brim_nbm_qpf_6h_west_v1` palette. NoData and finite QPF below 0.01 inch are
transparent in the image; painted pixels have alpha 255. Each target state is
an immutable pair: a lossless VP8L RGBA8 WebP and a gzip application payload
containing a headerless north-to-south, west-to-east, row-major little-endian
uint16 grid. Numeric values are inches with scale 0.001, offset 0, NoData 65535,
valid stored values 0 through 65534, and pixel-is-area semantics. The numeric
grid has the same 720 by 733 EPSG:3857 extent as the image. Overflow fails.

**Numerical encoding.** For each finite in-range
binary64 inch input after the millimetre conversion, choose the nearest
integer thousandth, resolving exact ties to even. Mathematical absolute
error relative to that input must be at most 1/2000 inch (0.0005 inch).
The reported decoded binary64 error may differ from that exact error.
This replaces the strict decoded-error check and preserves the wire format.

One R candidate root contains `nbm_qpf_candidate.json`, `validation.json`,
`preflight.csv`, exactly 40 referenced WebPs, and exactly 40 referenced
`.u16le.gz` numeric grids under `docs/data/nbm-qpf/nbm/qpf/`. The candidate manifest has no wall-clock
generation field and declares itself nonpublication output. The validator
recomputes time relationships, paired-target closure, byte counts, SHA-256
values, numeric gzip/decode/grid contracts, palette/alpha membership, WebP
encoding and dimensions, cycle maximum, and the cycle-level displayed legend
cap. A deterministic SHA-256 `forecast_state_id` binds the scientific metadata
and final identities of both representations. Validation rejects missing,
duplicate, swapped, unexpected, hash-mismatched, wrong-duration, wrong-cycle,
wrong-CRS, wrong-endianness, corrupt-gzip, or dimension-mismatched state. The
gzip wrapper is part of the file bytes; it is not an HTTP `Content-Encoding`.
The entry point refuses any output root under canonical `docs/data` and
requires a new absent output directory.

Run offline tests and a candidate build from the repository root:

```sh
Rscript tests/test_nbm_qpf.R
Rscript tests/test_nbm_qpf_controlled_samples.R
BRIM_NBM_QPF_OUTPUT_ROOT=/tmp/nbm-qpf-candidate \
BRIM_NBM_QPF_CYCLE_UTC=2026-08-17T18:00:00Z \
BRIM_NBM_QPF_REPEAT_BUILD=true \
Rscript scripts/build_nbm_qpf_candidate.R
```

The controlled-sample test uses the separately retained research workspace when
available and otherwise reports a skip. The explicit cycle above is an example,
not a scheduled or freshness promise. Repeat-build mode downloads one validated
source set once, produces it twice, and requires 40/40 image and numeric
byte/hash/name identity plus semantic candidate-manifest, state bindings,
palette, cycle maximum, and legend identity before delivering the first
candidate.

The separate publication candidate has public schema `1.0.0`, one complete
cycle, and only the approved manifest and immutable-target paths. On fresh
`origin/main`, the callback classifies a complete candidate as NEW, SAME, STALE,
or conflicting same-cycle state. An absent canonical product establishes an
explicit 40-target `bootstrap` state. The current legacy ten-lead public state
is accepted only as a precisely validated migration source: a newer complete
f240 cycle replaces it with one bootstrap cycle. The next newer cycle establishes
`steady` state with current and previous complete cycles and exactly 80 targets;
every later advancement retains old current as previous and prunes only the old
previous files within `docs/data/nbm-qpf/nbm/qpf/`. SAME and STALE are successful
no-ops; malformed canonical state or conflicting same-cycle identity fails
closed. The strict public validator rejects a one-cycle tree unless bootstrap is
explicitly allowed for initial seeding.

The only mutable path is `docs/data/nbm-qpf/nbm_qpf_manifest.json`; immutable
targets are owned only beneath `docs/data/nbm-qpf/nbm/qpf/`. The public manifest
selects targets and records current/previous cycles, the locked source, palette,
numeric encoding, spatial and freshness contracts, cycle-level legend metadata,
the exact 40-lead sets, per-target state bindings, times/units/bounds/dimensions,
bytes and SHA-256. Consumers must never select by directory listing or filename
time. The selected-frame numeric representation supports exact hover values;
this does not add or redefine a cumulative or total-QPF product.

The workflow's approved primary times are +138 minutes after each primary NBM
cycle, with fallback at +190 minutes. The primary remains ten minutes behind the
established Snow Levels primary source-readiness probe, and the fallback avoids
the start-of-hour high-load period. Merge, dispatch, publication, and Pages
verification remain separate maintainer decisions. Private consumer support
for the additive f240 and selected-frame numeric fields was prepared separately;
private implementation is not copied into this public repository.

## Nonproduction workflows

The manual-only **Build SNOTEL SMS synthetic replay (QA)** workflow
`qa-snotel-sms-saved-replay.yml` calls
`scripts/soil_moisture/snotel_saved_replay.py` with a pinned, invented seven-sensor
fixture and fixed clock. It performs no provider acquisition or publication.
Only its synthetic aggregate summary and source-hash manifest are retained as
14-day Actions artifacts; native checkpoints remain in runner temporary storage.
Synthetic success does not authenticate private observations or establish
98-sensor operational capacity. Manual hosted execution needs separate approval.

The manual HRRR sandbox writes diagnostic files and an Actions artifact only.
The weekly/manual USGS groundwater candidate preview writes a review artifact
only. The wind watchdog reads wind manifests/state and can dispatch ASOS/AWOS,
GFS, HRRR, and NBM writers on the selected ref; it does not itself commit or
publish repository data.

These workflows must not be described as additional product families.

<a id="snotel-sms-current-wy-snapshot-inactive-offline-implementation"></a>

<a id="snotel-sms-current-wy-snapshot-manual-first-product-commissioning"></a>

## SNOTEL SMS current-WY successor product

`scripts/soil_moisture/snotel_snapshot.py` implements the versioned
`snotel-sms-current-wy-1` pair under `docs/data/snotel-sms/`. The retained
publication established the first generation. Native acquisition uses the public
catalog at `data/input/snotel_sms_catalog.json` and the acknowledged predecessor.
`scripts/snotel_sms_publisher.py` validates and reconciles both files through
the shared publisher.

The planner pins one fixed UTC−08 source calendar and requests only October 1
through the latest completed day in that same ending-year WY. October 1 can
return `NO_ELIGIBLE_INTERVAL` with zero requests. It has no previous-WY catch-up,
overlap, fallback or annual-maintenance acquisition option. Complete 365/366-day
saved-input fixtures test serializer capacity separately; publication callbacks
reject their use as routine prior-year refreshes at rollover.

Caller-pinned metadata and membership must describe exactly 32 station groups
and 98 SMS sensors. Saved captures are validated station at a time through the
unchanged native adapter and shared scientific reducer. Any required station
failure holds the whole replacement. Successful empty, omitted, missing and
withheld outcomes remain distinct from numeric observations. Both files together
must fit 32 MiB without truncation; legacy replay limits are unchanged.

See [native consumer semantics](BRIM_CONSUMER_CONTRACT.md#snotel-sms-current-wy-successor-pair)
and [standing and finite operation](SOIL_MOISTURE_OPERATIONS.md#standing-operation).
With standing clearance, **Run workflow** on main selects the same completed
source cutoff as a scheduled event. Both entry points require an authenticated
predecessor, reviewed source, available daily allowance and matching clearance.
The source-bound guard repeats admission before publication. A separate manual
synthetic QA workflow exercises saved inputs.

The transport allows at most 32 serial station requests, each with one attempt, zero retries/redirects, 1 MiB body-read allowance and 60 seconds
acquisition; aggregate ceilings are 32 MiB and 1,920 seconds. A station failure or
Retry-After holds the whole candidate. A fully measured HTTP 200 with a recognized
station-local validation failure permits the remaining authorized stations to be
read. Publication still requires the complete product. An ambiguous response,
transport failure or provider restriction stops further transfers.

After a normal acquisition-child exit, the preparation log records bounded
terminal classifications and measured or unknown bytes. The receipt binds the
source, run, attempt, policy digest and cutoff. It omits station identifiers,
roster order, headers and payloads. A later eligible day can proceed after a
fully accounted failed acquisition under the same standing source and policy.
An active restriction, incomplete accounting, missing evidence or conflicting
receipt holds admission. Both triggers consume the same daily allowance.

A settled standing predecessor binds the successful run, exact event source,
publication commit, product generation and former policy digest. Both preparation
and publication authenticate the terminal jobs and product lineage. Spending and
unknown historical directives remain recorded on their original dates.

Only the two validated product files and
shared integrity metadata can become an artifact. The separate main-only writer
uses the existing publisher queue and owns no other feed paths.

`scripts/soil_moisture/snotel_year_end.py` is a manual no-provider export helper.
It verifies an explicitly selected committed generation for an ended WY and
copies the original two files plus `provisional-export.json` to a separately
authorized private destination. Status is **PROVISIONAL — NOT FINALIZED**;
missing/withheld coverage and unfinished tail remain truthful. It does not query
an old year, calculate references, choose current main, or run at rollover.
Real export location/permission and any public historical placement are separate
decisions. See the Phase B procedure in
[soil operations](SOIL_MOISTURE_OPERATIONS.md#phase-b-operating-candidate-and-provisional-export).

## Change triggers

Update this inventory when any of the following changes:

- a workflow, cadence, entry script or upstream source;
- an official, compatibility or static-context path;
- a manifest or serialized field contract;
- a BRIM entry point or freshness/fallback rule;
- an observed product class changes from active to compatibility/deprecated;
- an empty-result or last-known-good guard changes;
- a material payload or runtime trend changes operational planning.

### SCAN/SNOTEL synthetic hosted qualification

The selected-source integration and nonpublishing Linux test route are documented
in [Soil SMS hosted qualification](SOIL_SMS_HOSTED_QUALIFICATION.md). This does not
activate acquisition/publication, release real SNOTEL catalog data, or resolve
the held history joins. Production and consumer readiness remain separate.

The original R11 snapshot and publication are preserved in Git history.
[Historical delivery](PUBLISHING_AND_OPERATIONS.md#finite-retained-snotel-r11-publication).

## Lean range source-integration candidate (local, unactivated)

The lean range route uses `scripts/dendra/live_cli.py` with the existing
provider, P1 state and private range-export modules. Its attended `family_child`
interface has no default transport or grant issuer. Source integration does
not authorize provider access, a public feed or a schedule.

`.github/workflows/qa-dendra-lean-saved-state.yml` declares a manual-only QA
route, default-off through `run_saved_qa`. It exercises synthetic family
pairs, denied authority, relocated state with retained UNKNOWN charges, and
missing/corrupt object refusal. The workload runs in a Linux network namespace
with no external network access and an additional Python socket audit guard.
It uses read-only repository permission, no secrets and no artifact upload.
Local validation does not establish workflow registration or a hosted run.

The QA fixtures generate synthetic identities and responses without a private
catalog. Real state, raw responses, grants, private plans and consumer previews
remain outside the public source selection. Actual hosted private-state
restore and acquisition require separate custody/input and execution approval.
See the [consumer boundary](BRIM_CONSUMER_CONTRACT.md#lean-private-v2-preview-boundary).

## Dendra retained CDFW dated points

The WY2027 product uses `docs/data/dendra-sms/current-wy/current.json` to locate
its SHA-256-addressed manifest and 15 stream shards. The approved generation
`19a2b8741a1c5e81b5c2369145ef5e8753da722487b5441227e0e4f86457fb06`
contains 30 CDFW observations across four stations on November 16 and 17, 2026.
Its manual retained release has no refresh cadence. Resolve station geometry
and stream membership through this generation's manifest.
