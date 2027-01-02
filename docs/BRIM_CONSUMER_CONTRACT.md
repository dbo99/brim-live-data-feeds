# BRIM producer-consumer contract

This document defines the public interface between this repository and the
separate private BRIM consumer. It documents current accepted paths and
semantics without reproducing private source.

The public producer owns retrieval, transformation, product QA, tracked
publication paths, manifests, and operational build evidence. The private BRIM
consumer owns lazy loading, consumer-side validation, display, source and time
presentation, failure isolation, and in-session fallback.

Verify the committed generation and its Pages delivery, the generation accepted
by the intended reader and the observation dates represented in each display.
For multi-plot products, check each daily or monthly observation series by
source identity and cutoff. Record the period of historical reference statistics
and fallback traces separately. Report an unchecked display's freshness as unknown.

The human product inventory is [PRODUCTS.md](PRODUCTS.md). Machine-readable
files remain authoritative for the fields they currently serialize.

Baseline audited: 2026-07-24; the audited commit is recorded in
[README.md](README.md).

## Hosting and path rule

The official Pages root is:

`https://dbo99.github.io/brim-live-data-feeds/`

A tracked repository path beneath `docs/` is published without the `docs/`
prefix. For example:

`docs/data/cdec_reservoir_latest.geojson`

is consumed as:

`https://dbo99.github.io/brim-live-data-feeds/data/cdec_reservoir_latest.geojson`

The private BRIM registry centralizes this base URL and constructs product URLs
from Pages-relative `data/...` paths. Their repository counterparts are under
`docs/data/...`.

## Producer-consumer crosswalk

| Family | Producer workflow | Build script | Canonical repository path(s) | Manifest-driven | Private BRIM consumer |
|---|---|---|---|---|---|
| CDEC reservoir | `.github/workflows/build-cdec-reservoir-feed.yml` | `scripts/build_cdec_reservoir_latest.R` | `docs/data/cdec_reservoir_latest.geojson`<br>`docs/data/cdec_reservoir_latest_summary.json` | No | Reservoir Ops helper |
| Major water-supply basin forecasts | `.github/workflows/build-major-water-supply-basin-forecasts.yml` | `scripts/build_major_water_supply_basin_forecasts.R` | `docs/data/major_water_supply_basin_forecasts.json` | No | Coordinated feature-branch layer; static geometry is consumer-owned and integration verification remains required before official publication |
| CBRFC Colorado River water-supply forecasts | `.github/workflows/build-cbrfc-major-water-supply-forecasts.yml` | `scripts/build_cbrfc_major_water_supply_forecasts.R` | `docs/data/cbrfc_major_water_supply_forecasts.json` | No | Coordinated feature-branch layer; separate three-record GLDA3/LKSA3 contract and publication transaction; static geometry is consumer-owned |
| CoCoRaHS | `.github/workflows/build-cocorahs-daily-precip-feed.yml` | `scripts/build_cocorahs_daily_precip_latest.R` | `docs/data/cocorahs_daily_precip_ca_latest.geojson` and summary<br>`docs/data/cocorahs_daily_precip_conus_latest.geojson` and summary | No | CoCoRaHS Ops helper |
| Delta operations | `.github/workflows/build-delta-ops-daily-summary.yml` | `scripts/build_delta_ops_daily_summary.R` | `docs/data/delta_ops_daily_summary_features.geojson`<br>`docs/data/delta_ops_daily_summary_summary.json`<br>`docs/data/delta_ops_x2_reference.geojson` | No | Delta Ops helper |
| GFS wind | `.github/workflows/build-gfs-wind-latest.yml` | `scripts/build_gfs_wind_latest.R` | `docs/data/wind/gfs_surface_wind_feed_manifest.json` and selected target | Yes | Shared wind helper |
| HRRR wind | `.github/workflows/build-hrrr-wind-latest.yml` | `scripts/build_hrrr_wind_latest.R` | `docs/data/wind/hrrr_surface_wind_feed_manifest.json` and selected target | Yes | HRRR wind helper |
| NBM guidance | `.github/workflows/build-nbm-wind-guidance-latest.yml` | `scripts/build_nbm_wind_guidance_latest.R` | `docs/data/wind/nbm_wind_guidance_feed_manifest.json` and selected target | Yes | NBM wind helper |
| NBM QPF | `.github/workflows/build-nbm-qpf.yml` | `scripts/build_nbm_qpf_candidate.R` | `docs/data/nbm-qpf/nbm_qpf_manifest.json` and selected paired WebP/numeric targets under `docs/data/nbm-qpf/nbm/qpf/` | Yes | Prepared manifest-driven layer with selected-frame numeric-value support; private implementation remains outside this repository |
| ASOS/AWOS | `.github/workflows/build-asos-awos-wind-latest.yml` | `scripts/build_asos_awos_wind_latest.R` | `docs/data/wind/asos_awos_wind_latest.geojson`, summary, and manifest | Both | Observed-wind helper |
| USGS streamflow | `.github/workflows/build-usgs-streamflow-latest-ca.yml` | `scripts/build_usgs_streamflow_latest_ca.R` | `docs/data/usgs_streamflow_latest_ca.geojson`<br>`docs/data/usgs_streamflow_latest_ca_summary.json` | No | Streamflow helper |
| USGS groundwater | `.github/workflows/build-usgs-groundwater-latest-ca.yml` | `scripts/build_usgs_groundwater_latest_ca.R` | `docs/data/usgs_groundwater_latest_ca.geojson`<br>`docs/data/usgs_groundwater_latest_ca_summary.json` | No | Groundwater helper |
| SCAN | `.github/workflows/build-scan-soil-moisture-latest.yml` | `scripts/build_scan_soil_moisture_latest.R` | Latest GeoJSON/summary, current-WY trace, depth style, water-day percentiles, monthly context, and prior-WY fallback under `docs/data/` | No | SCAN helper |
| SNOTEL SMS | `.github/workflows/build-snotel-sms-current-wy.yml` | `scripts/soil_network_workflow.py` | `docs/data/snotel-sms/index.json` and its authenticated `current-wy.json` | Two-file index | Acceptance depends on the reader's support for the selected generation. |
| Snow-pillow | `.github/workflows/build-snow-pillow-latest.yml` | `scripts/build_snow_pillow_latest.R` | Latest GeoJSON/summary, current-WY trace, water-day percentiles, monthly context, prior-WY fallback, and normal medians under `docs/data/` | No | Snow-pillow helper |
| Winter Storm Levels | `.github/workflows/build-winter-storm-levels.yml` | `scripts/build_winter_storm_levels.R` | `docs/data/winter-storm-levels/winter_storm_levels_manifest.json` and selected target | Yes | Prepared for the additive f240 lead set; private implementation remains outside this repository |

The established relationships were verified from the producer workflow/script,
tracked output, private registry path, and corresponding private helper. Forecast
rows record their current producer/public/consumer state; canonical file presence
does not by itself establish private consumer integration. The
complete repository path classification, including compatibility and producer/QA
files, is maintained in [PRODUCTS.md](PRODUCTS.md).

For eligible reservoir fallback candidates, `cnrfc_fallback_status` distinguishes an unqueried station, a retrieval or parsing failure, and a response without parseable storage. These outcomes leave fallback measurements and observation times null. The parsed-row count includes only numeric observations.


## Common contract semantics

### Format and compression

- Official browser products are uncompressed JSON, GeoJSON, CSV,
  product-specific lossless WebP, or an explicitly declared product-specific
  application payload served by GitHub Pages.
- Actions QA artifacts are ZIP archives and are not product URLs.
- GFS and HRRR wind grids are arrays of U and V records with grid headers and
  data arrays.
- NBM guidance and point products are GeoJSON FeatureCollections. Winter Storm
  Levels targets are GeoJSON line FeatureCollections selected only through their
  manifest.
- NBM QPF targets are manifest-selected pairs: lossless VP8L RGBA8 WebPs and
  gzip-wrapped headerless little-endian uint16 numeric grids. Gzip is part of
  the application payload bytes, not HTTP `Content-Encoding`.
- CSV context products must retain a header row and product-specific key
  columns used by the consumer.

Changing format, compression, array shape, root JSON type, CSV delimiter or
filename is a contract change.

### Coordinates and CRS

Point GeoJSON and context coordinates are longitude/latitude compatible with
WGS84/EPSG:4326 display. GFS/HRRR grid headers describe their
longitude/latitude grid. The NBM QPF contract explicitly declares an
EPSG:3857 raster plus WGS84/Leaflet bounds. Products do not share a universal
machine CRS field.

Changing coordinate order, longitude convention, geometry type, grid scan
orientation or CRS requires coordinated consumer support.

### Null, missing and zero

- JSON null and absent fields are not equivalent to numeric zero.
- Zero precipitation, zero SWE and calm/zero wind can be valid observations.
- Missing storage is not zero storage.
- Missing discharge/stage means the streamflow feature is not drawable as a
  current observation.
- CSV blank cells are missing unless a product explicitly defines otherwise.
- NaN and Infinity must not appear in strict JSON.

Producers should serialize explicit nulls where they are already part of the
product convention. Consumers must not infer zero from absence.

### Time

UTC is the machine and QA standard. Pacific Time
(`America/Los_Angeles`) is the normal user-facing display.

These concepts must remain distinct:

- **Retrieval time:** when the upstream response was obtained.
- **Observation time:** when a station value was observed.
- **Model initialization/reference time:** the model cycle.
- **Forecast valid time:** when a forecast field applies.
- **Build time:** when the producer assembled the product.
- **Publication time:** when an official commit/deployment became available.

Current products do not contain all six concepts and do not name them
uniformly. A missing concept must remain missing or explicit null; build time
must not be relabeled as observation or publication time.

### Attribution and limitations

Provider identity, official source link, provisional-data warning, units and
known product limitations must remain available through product fields,
manifests, summaries or stable documentation. BRIM is a screening and
situational-awareness consumer, not the legal or scientific source of record.

## Verified minimum consumer contracts

These tables record the compact minimum verified from tracked public products,
producer serialization, manifests, and the read-only consumer audit. They are not
JSON Schemas, do not make every producer field mandatory, and do not prevent
additive fields. JSON types are shown explicitly; `number|null` and `string|null`
mean the property is present in the audited product but may be JSON null. CSV
types are logical interpretations because CSV does not encode types.

Pages removes the leading `docs/` from repository-relative paths. Use the
published summary for current counts and coverage. Product-specific limits
and file ownership are documented in [the product catalog](PRODUCTS.md).

### Point and operational products

| Family and canonical path | Root/geometry | Minimum identity/location | Minimum values and units | Time, status, source, and missing behavior | Companion/compatibility status |
|---|---|---|---|---|---|
| CDEC reservoir<br>`docs/data/cdec_reservoir_latest.geojson` | GeoJSON `FeatureCollection`; Point coordinates `[longitude, latitude]` numbers | `cdec_id:string`, `reservoir_name:string` | `display_storage_af:number|null` acre-feet, `display_storage_maf:number|null`, `display_storage_source:string`; optional `capacity_af:number|null`, `pct_capacity:number|null` | `display_obs_datetime_utc:string|null` is selected observation time; `display_obs_age_hours:number|null`; `feed_build_time_utc:string`; `obs_stale_12h:boolean`, `obs_stale_24h:boolean`; `has_storage_value:boolean`; `source_url:string`. Null storage is missing, not zero. | `docs/data/cdec_reservoir_latest_summary.json` is a canonical JSON status/coverage object; no compatibility path is classified. |
| Major water-supply basin forecasts<br>`docs/data/major_water_supply_basin_forecasts.json` | Geometry-free JSON object; `schema_version:string`, `product_id:string`, `roster_version:string`, `generated_at:string`, `publication_mode:string`, exact expected/actual counts, `source_summary:object`, `family_health:object`, `operational_notices:array`, `records:array` | `forecast_key:string` is the RFC/LID/product identity; `rfc:string`, `nws_lid:string`, `product_type:string`, `display_name:string`. Join only by `forecast_key`. | Water-year variant: `forecast_statistic:"median"`, `forecast_volume:number|null`, `forecast_volume_units:string|null`, `percent_mean:number|null`, `percent_median:number|null`. Ten-day variant: Day 3/5/10 median volume/date pairs, Day 3/5 deterministic volume/date pairs; no deterministic Day 10. April-July variant: `forecast_statistic:"50_percent_exceedance"`, direct `forecast_volume:number|null`, `percent_average:number|null`, `percent_median:number|null`, `normal_average_volume:number|null`, `forecast_period:"April-July"`. Seasonal and ten-day records carry reviewed `normalized_units` and exact `source_units`. | All variants: source issue/update time as applicable, `last_successful_retrieval_at:string|null`, `last_attempt_at:string`, `attempt_outcome:string`, `failure_stage:string|null`, `stale_since:string|null`, `valid_through:string|null`, `value_origin:string`, `metric_state:object`, `status:string`, `missing_reason:string|null`, `source_url:string`, `source_page_signature:string|null`, `diagnostic:object`. Missing is null, never zero. | One canonical 51-record CNRFC payload; no compatibility geometry or manifest. Each metric state supplies source time, validity, eligibility and missing semantics. The browser joins consumer-owned reviewed polygons by `forecast_key`. |
| CBRFC Colorado River water-supply forecasts<br>`docs/data/cbrfc_major_water_supply_forecasts.json` | Separate geometry-free JSON object; schema/product/roster/generation/publication metadata, exact three-record count, aggregate `source_summary:object`, three independent `family_health` entries, `operational_notices:array`, `records:array` | Ordered keys `CBRFC:GLDA3:APR_JUL_WSUP`, `CBRFC:GLDA3:WATER_YEAR_INFLOW`, `CBRFC:LKSA3:LOCAL_INTERVENING_MONTHLY`; product types are `april_july_water_supply_forecast`, `water_year_unregulated_inflow_forecast`, `lake_mead_local_intervening_monthly_forecast` | GLDA3 records retain their direct scalar contracts. LKSA3 has no aggregate volume: `monthly_forecasts:array` contains 12 ordered items with raw/corrected month and override provenance, direct `forecast_volume:number`, direct `percent_median:number`, exact `source_statistic:"ESP 50% EXCEEDANCE"`, `source_percentage_label:"%Med"`, monthly validity and metric state; record units are exact `source_units:"KAF"`, normalized `kaf`. | Every record independently carries attempt/failure, source-anchored freshness/expiry, LKG, exact `source_url`, `retrieval_url`, `summary_url`, `archive_url`, signature and diagnostics. GLDA3 expiry is period-specific. LKSA3 source freshness is independently configured at 40 calendar days; each item is `not_yet_valid`, current, stale or expired according to source age and its Pacific month boundaries. Zero is valid when directly dated/published; null is never zero. | No CNRFC coupling, geometry, coordinates, manifest, Reclamation operations link or compatibility path. The direct total-Lake-Mead endpoint currently publishes no record, so no total key or Powell-plus-local calculation exists. The reviewed July 2026 January-label correction is identified by `CBRFC_LKSA3_LOCAL_JANUARY_ROLLOVER_2026`. |
| CoCoRaHS<br>`docs/data/cocorahs_daily_precip_ca_latest.geojson`<br>`docs/data/cocorahs_daily_precip_conus_latest.geojson` | GeoJSON `FeatureCollection`; Point geometry; properties also carry `latitude:number`, `longitude:number` | `stationNumber:string`, `stationName:string` non-empty after trimming | `precip:number`, `gaugeCatch:number`, `precipIsTrace:boolean`, `gaugeCatchIsTrace:boolean`, `units:string` (current producer uses English units) | `obsDateTime:string` is station observation time; `feedBuildTimeUtc:string`; `sourceWindowStartDate:string`, `sourceWindowEndDate:string`; `source:string`, `stationUrl:string`. Trace is represented by its boolean, not by treating zero as missing. | Paired CA/CONUS summary JSON objects are canonical and add the run-wide integer `omitted_missing_station_name`; optional snow/notes properties may be null. No manifest or compatibility path. |
| Delta operations<br>`docs/data/delta_ops_daily_summary_features.geojson` | GeoJSON `FeatureCollection`; operational Point features; X2 reference is a separate Point FeatureCollection | `feature_key:string`, `display_name:string`, `feature_type:string`, `metric_name:string` | `value_raw:string`, `value_numeric:number|null`, `units:string`, `label_text:string`; current units include cfs, km, TAF, KAF/day, percent, and status text | `report_date:string` is the source report date; `feed_build_time_utc:string`; `source_name:string`, `source_url:string`, `preliminary_notice:string`; null numeric values retain their raw/status representation. | Compact summary and `docs/data/delta_ops_x2_reference.geojson` are canonical. `docs/data/delta_ops_daily_summary.json` is producer/QA metadata with unresolved consumer ownership. |
| ASOS/AWOS observed wind<br>`docs/data/wind/asos_awos_wind_latest.geojson` | GeoJSON `FeatureCollection`; Point; root also carries product metadata and bounding box | `station_id:string`; Point location | `wind_dir_degrees:number`, `wind_speed_kt:number`, `wind_speed_mph:number`, `wind_speed_ms:number`, `wind_gust_mph:number|null`, `has_gust:boolean` | `observation_time_utc:string`; `age_hours:number`; `source:string`. Null gust plus `has_gust:false` means no gust reported, not zero gust. | Summary and manifest are canonical status products. Manifest `public_files:object` selects `geojson:string`, `summary_json:string`, and `manifest_json:string`; `stale_after_hours:number` and `is_stale:boolean` report feed state. No separate compatibility output. |
| USGS streamflow<br>`docs/data/usgs_streamflow_latest_ca.geojson` | GeoJSON `FeatureCollection`; Point | `site_no:string`, `station_nm:string` | `q_cfs:number|null`, `stage_ft:number|null`; `has_latest_iv_q:boolean`, `has_latest_iv_stage:boolean` | `q_datetime_utc:string|null`, `q_obs_age_hours:number|null`, `stage_datetime_utc:string|null`, `stage_obs_age_hours:number|null`; `q_stale_6h:boolean`, `q_stale_24h:boolean`, `q_stale_72h:boolean`; `latest_status:string`; `feed_build_time_utc:string`. Both live values null means no drawable current observation, not zero. | `docs/data/usgs_streamflow_latest_ca_summary.json` is a canonical JSON coverage/status object. Publication requires 100 sites with latest discharge. No compatibility path. |
| USGS groundwater<br>`docs/data/usgs_groundwater_latest_ca.geojson` | GeoJSON `FeatureCollection`; Point | `site_no:string`, `station_nm:string` | `latest_wl_ft_bgs:number`, `latest_wl_units:string` (feet in current product), `latest_wl_source:string`; `has_api_latest_wl:boolean` distinguishes API measurement from index fallback | `latest_wl_datetime_utc:string`, `latest_wl_date:string`, `latest_age_days:number`; `latest_wl_status:string`, `latest_status:string`; `feed_build_time_utc:string`; source-specific optional API/history fields may be null or absent. | `docs/data/usgs_groundwater_latest_ca_summary.json` is a canonical JSON coverage/status object; no compatibility path. |
| SCAN soil moisture<br>`docs/data/scan_soil_moisture_latest.geojson` | GeoJSON `FeatureCollection`; Point; canonical trace is CSV | `station_uid:string`, `station_name:string`, `site_code:number` | `display_sms_pct:number` volumetric percent, `display_depth_in:number`; trace logical keys `station_uid`, `site_code`, `depth_in`, `water_year`, `water_day`, `sms_pct` | `display_obs_datetime_utc:string`, `display_obs_age_days:number`, `display_status_class:string`, `feed_build_time_utc:string`; `source_url:string`. Optional context failure must not invalidate valid latest data. | Latest summary and current-WY trace are canonical. Trace summary is producer/QA. `scan_depth_style.csv`, percentiles, monthly context, and prior-WY fallback are consumer context; only depth style is staged by the scheduled writer. |
| Snow-pillow SWE<br>`docs/data/snow_pillow_latest.geojson` | GeoJSON `FeatureCollection`; Point; canonical trace is CSV | `station_uid:string`, `provider_station_id:string`, `station_name:string`, `provider:string` | `latest_swe_in:number|null`, optional `latest_snow_depth_in:number|null`; trace logical keys `station_uid`, `provider_station_id`, `water_year`, `water_day`, `swe_in` | `latest_swe_date_local:string|null`, `latest_swe_age_days:number|null`, `latest_swe_staleness_class:string`, `latest_swe_report_status:string`, `latest_swe_source_class:string|null`, `feed_build_time_local:string`; null SWE is missing/no recent value, while numeric zero can be valid. | Latest summary and current-WY trace are canonical. Latest summary and producer/QA trace summary add a `refresh:object` without changing station or trace rows. Percentiles, monthly context, prior-WY fallback, and normal medians are static/manual consumer context. |

### Manifest-selected forecast products

| Family and manifest | Manifest selection contract | Selected product structure and minimum values | Time, status, missing/error behavior | Compatibility status |
|---|---|---|---|---|
| GFS<br>`docs/data/wind/gfs_surface_wind_feed_manifest.json` | Root `entries:array`; each usable entry has `product_id:string`, `model_cycle_utc:string`, `forecast_hour:number`, `valid_time_utc:string`, `relative_url:string`, `file_bytes:number`, and `status:string`. `browser_selection.supported_lead_hours:array` documents Current/+24 selection; `stale_after_hours:number` is feed freshness metadata. | Entry target is a two-element JSON array of U/V objects. Each has `header:object` and numeric `data:array`; headers require `parameterNumber:number`, `parameterNumberName:string`, `parameterUnit:string`, `nx:number`, `ny:number`, `lo1:number`, `la1:number`, `lo2:number`, `la2:number`, `dx:number`, `dy:number`, `refTime:string`, and `forecastTime:number`. Wind component unit is m/s. | `model_cycle_utc` is model init; `forecast_hour` plus init identifies `valid_time_utc`; manifest `generated_utc` is build generation. A missing/unresolvable entry is unusable. `status` describes entry production/reuse, not meteorological validity. | `docs/data/wind/gfs_surface_wind_latest.json` and its summary are compatibility outputs; current BRIM selection is manifest-driven. |
| HRRR<br>`docs/data/wind/hrrr_surface_wind_feed_manifest.json` | Root `entries:array`; entries require `product_id:string`, `requested_lead_hours:number`, `target_valid_time_utc:string`, `target_distance_minutes:number`, `model_cycle_utc:string`, `forecast_hour:number`, `valid_time_utc:string`, `relative_url:string`, `file_bytes:number`. `browser_selection.supported_lead_hours:array` defines Current/+6/+12; `stale_after_hours:number`. | Selected target is the same two-record U/V JSON structure and header fields as GFS, with numeric component arrays in m/s. `domain:object`, `grid:object`, and `earth_relative_winds_confirmed:boolean` carry spatial/vector state. | Target time and actual valid time remain distinct; the consumer rejects entries outside its target tolerance. Root `target_failures:array` can report unavailable targets. A load failure may retain the previous in-session field. | `docs/data/wind/hrrr_surface_wind_latest.json` and its summary are compatibility outputs; current BRIM selection is manifest-driven. |
| NBM<br>`docs/data/wind/nbm_wind_guidance_feed_manifest.json` | Root `entries:array`; each entry requires `feed_version:string`, `target_lead_hours:number`, `model_cycle_utc:string`, `forecast_hour:number`, `valid_time_utc:string`, `relative_url:string`, `feature_count:number`. Root `target_lead_hours:array`, `published_support_lead_hours:array`, and `support_window_hours:number` describe selection support. | Selected target is a GeoJSON `FeatureCollection` of Points. Minimum properties are `grid_i:number`, `grid_j:number`, `wind_dir_degrees:number`, `wind_p10_mph:number`, `wind_p50_mph:number`, `wind_p90_mph:number`, `gust_p10_mph:number`, `gust_p50_mph:number`, `gust_p90_mph:number`. | Init, forecast hour, valid time, and manifest `generated_at_utc` are distinct. The current manifest has no common `product_id`, stale field, or universal error/status envelope. Missing/unresolvable entries are unusable; the browser may retain its prior in-session field. | `docs/data/wind/nbm_wind_guidance_latest_summary.json` is producer/QA metadata, not a compatibility latest field. |
| Winter Storm Levels<br>`docs/data/winter-storm-levels/winter_storm_levels_manifest.json` | Root requires `product_id:"winter_storm_levels"`, supported `schema_version` and `contract_version`, accepted `status`, `source`, `domain`, `contour`, `freshness`, `cycle_time_utc`, retrieval/publication times, `target_count`, complete-set `diagnostics`, and `targets`. Each target requires source/cycle/valid/validity-window/lead, exact provenance URLs/inventory record, relative `path`, media type, SHA-256, bytes, feature count, contour levels, source-grid diagnostics, and output bounds. Consumers select the newest supported cycle and explicit valid-time entry; never list the directory. | Target is a GeoJSON `FeatureCollection` of `LineString` features in WGS84. Required properties are `product_id`, `source_id`, `parameter:"snow_level"`, `definition`, numeric `level_ft_msl`, `label`, `unit:"ft_msl"`, `cycle_time_utc`, `valid_time_utc`, numeric `lead_hours`, segment, and length. Contour elevations are configured 1,000-foot multiples; absence of a level is not zero. | Consumer recomputes active target windows and cycle status: current through 9 h, delayed usable through 15 h, stale LKG through 24 h, then expired; no active target also expires. Target validity is ±3 h. Missing/unresolvable/checksum-invalid targets are load failures. `source_unavailable`, `variable_missing`, `fetch_failed`, `decode_failed`, `validation_failed`, and `publication_failed` are attempt diagnostics and never make prior values look current. | No compatibility latest file. Steady state is two exact 41-target cycles (f001 plus f006 through f240 every six hours). The legacy 11-lead state is migration input only. |
| NBM QPF<br>`docs/data/nbm-qpf/nbm_qpf_manifest.json` | Public schema `1.0.0` requires `product_id:"nbm_qpf"`, generation time, exact source/palette/numeric/spatial/freshness/state-binding contracts, explicit `retention_mode`, current/previous cycle identities, and one bootstrap or two steady complete cycle objects. Each complete cycle has every six-hour lead from f006 through f240 and cycle-level maximum/cap/overflow. Each target binds image and numeric identities through `forecast_state_id` and carries cycle, lead, preceding-six-hour start/end/valid times, source semantics, units, content-addressed paths, media/encoding, 720x733 dimensions, bounds, bytes, SHA-256, and palette/numeric identities. | The image is lossless VP8L RGBA8 WebP. Its paired numeric application payload is gzip-wrapped, headerless, row-major north-to-south/west-to-east little-endian uint16 on the exact same 720x733 EPSG:3857 pixel-is-area grid. Stored values use inches, scale 0.001, offset 0, NoData 65535, and valid range 0..65534. Transparent image pixels are NoData or below 0.01 inch; numeric values preserve sub-palette-threshold finite QPF. | Source-cycle age is current through 9 h, delayed through 15 h, stale through 24 h, and expired afterward. Consumers resolve only manifest targets, verify both hashes, state binding, gzip/decode/grid contract, and keep source cycle separate from valid time. Missing, swapped, mixed-cycle, incomplete, malformed, checksum-invalid or decode-invalid state is unavailable. | No compatibility file and no directory-listing fallback. Steady state is exactly 80 image/numeric pairs across current and previous cycles. The legacy ten-lead image-only state is accepted only for one-time producer migration. |

### NoData, null, empty, and error representation

- There is no universal literal `NoData` sentinel. JSON null, an absent optional
  property, and numeric zero are distinct.
- An empty `features` or `entries` array is syntactically valid JSON but is not
  proof of an acceptable product. Product-specific producer gates and consumer
  requirements decide whether it is usable.
- An empty object has no repository-wide success meaning. Required manifest,
  header, identity, and measurement members must still be present.
- Current GFS entries expose `status`; HRRR exposes `target_failures`; ASOS
  summary/manifest expose `status`/`is_stale`; station products expose
  product-specific status/stale/source fields. NBM has no equivalent universal
  error field. Do not invent one in consumer code.
- Producers may serialize optional source/context properties as null or omit
  them. Consumers must tolerate both only for fields documented as optional;
  required selection/identity fields remain mandatory.
- HTTP errors, malformed roots, missing manifest targets, unequal U/V arrays, and
  non-finite numeric data are load failures, not empty successful products.

## Product-specific acceptance

This section identifies the stable concepts the consumer currently depends on.
It deliberately avoids reproducing full private parsing code or copying every
serialized field. Current field sets can be inspected in the tracked products
and producer scripts.

### CDEC reservoir

- Required entry point: GeoJSON FeatureCollection.
- Consumer identity: reservoir/CDEC identifiers and station name.
- Core display concepts: display storage value/source, observation time/age,
  capacity where available, data-quality state and source links.
- Units: acre-feet, percent capacity, feet and cfs where applicable.
- Missing storage remains a visible no-current-value state. For a withheld
  reading, its storage and dependent values are null. Valid readings at the
  same station remain available. The summary lists each exclusion by
  `cdec_id`, source and reason in `withheld_storage` and counts stations
  with usable storage in `output_features_with_storage`. Ordinary missing
  values do not count as exclusions.
- Selected time and age belong to the displayed reading. They remain null
  without a selected observation instant, including a daily-only row without
  a parsed instant. False stale flags in that case do not establish freshness.
  A source timestamp can remain as context even when its reading is withheld.
- Fallback priority: CDEC latest, CDEC daily-midnight, selective CNRFC
  observed/current fallback.
- Current consumer stale states: older than 12 hours and older than 24 hours.

### Major water-supply basin forecasts

- The producer publishes 51 deterministically ordered roster records: the
  reviewed 15 CNRFC FNF basin and direct SACC0, VNSC0 and MLIC0 water-year
  identities; one short-range accumulation identity for each of the 15
  individual major basins; and 18 April-July identities covering the same 15
  basins plus the three direct indices. Product 2 does not apply to the three
  index identities or generalized Colorado geometries. CBRFC is not embedded in
  this schema; it has its own schema-1 payload and publication transaction.
- `forecast_key`, not LID alone, is the durable join key because RFC and product
  type are part of identity. Consumers must reject duplicate keys, treat a
  missing expected key as unavailable rather than crashing, and tolerate unknown
  additive keys with a warning. They must reject unsupported schema major
  versions. A roster key removal, rename or semantic reuse is a breaking change;
  add a new key and preserve/deprecate the old key through explicit review.
- The consumer owns static reviewed polygons. The public live payload must have
  no geometry, coordinates or component-watershed inventory.
- Product-9 forecast volume, units, percent of mean and percent of median are
  direct CNRFC page values. Product-2 median Day 3/5/10 and deterministic Day 3/5
  fields are direct cumulative table values selected by ordered forecast-date
  column, with each actual table date retained. Consumers must not reconstruct
  missing values, calculate accumulated volume from flow, read ensemble members,
  derive percentages, sum basins, build indices from components, or infer a
  deterministic Day 10 value.
- Product-7 `forecast_volume`, `percent_average`, `percent_median` and
  `normal_average_volume` are direct source values. `Median Forecast` is
  cross-checked against the matching tabular `50% Exceed` value and published as
  `forecast_statistic: "50_percent_exceedance"`. Consumers must preserve
  the direct percent of mean under `percent_average`, the legacy wire key
  representing percent of mean; preserve the distinct headline
  `Percent of Median` as `percent_median`; and treat `normal_average_volume` as
  the legacy wire key representing mean reference volume. Neither percentage
  may be derived from volume or a reference denominator, and wire-key names must
  not be exposed as human-facing labels.
- `forecast_issued_at` and product-2 `source_data_updated_at` are source times;
  `last_successful_retrieval_at` is the retrieval that supplied current-source
  values, `last_attempt_at` is the last materially distinct canonical attempt,
  and top-level `generated_at` changes only on promotion. Consumers must use
  source time—not retrieval, generation, commit or Pages time—for freshness.
- Each display number has a same-name `metric_state` entry. Consumers select
  eligibility from that metric, never infer it only from record status:

  | Metric status | Value origin | Numerical value | Map eligible | Popup eligible | Meaning |
  |---|---|---:|---:|---:|---|
  | `current` | `current_source` | yes, including zero | yes | yes | Valid source metric within freshness and validity policy |
  | `source_stale` | `current_source` | yes | no | yes | Current attempt parsed, but source age/water-year policy is stale |
  | `stale_last_known_good` | `last_known_good` | yes | no | yes | Current attempt failed; unexpired prior value retained |
  | `expired` | `current_source` or `last_known_good` | yes | no | yes | Validity window ended; value retained only as labeled provenance |
  | `unavailable` | `none` | no | no | no | Source explicitly confirms no value |
  | `failed_no_data` | `none` | no | no | no | Fetch/parse/validation failed and no value can be retained |

  Null must never be coerced to zero; numeric zero remains a valid current value.
  Record `current_partial` means at least one metric is current and at least one
  is not; the metric states identify the exact usable fields. Other record
  summary states are `current`, `source_stale`, `stale_last_known_good`,
  `expired`, `unavailable` and `failed_no_data`.

  | Record status | Derived summary rule |
  |---|---|
  | `current` | Every display metric is current |
  | `current_partial` | At least one display metric is current and at least one is not |
  | `source_stale` | No current metric; at least one successfully parsed metric is source-stale |
  | `stale_last_known_good` | No current/source-stale metric; at least one unexpired prior metric is retained |
  | `expired` | No current/stale-LKG metric; at least one numerical provenance value is expired |
  | `unavailable` | Source-confirmed absence and no retained numerical value |
  | `failed_no_data` | Current attempt failed and no current/prior numerical value is usable |
- Product-9 metrics become source-stale 72 hours after
  `forecast_issued_at` (or on water-year mismatch) and expire after 168 hours.
  Product-2 metrics become source-stale 36 hours after
  `source_data_updated_at`, with `forecast_issued_at` only a documented fallback;
  each expires at the first America/Los_Angeles midnight after its actual table
  valid date. Product-7 metrics become source-stale 36 hours after
  `forecast_issued_at` and expire at August 1 00:00 America/Los_Angeles for the
  record's water year. These are reviewed configurable starting policies.
- `attempt_outcome` separates `success`, `source_unavailable`, `fetch_failed`,
  `parse_failed` and `validation_failed`. `failure_stage` is null on success and
  otherwise `source`, `fetch`, `parse` or `validate`. An HTTP/DNS/timeout error is
  not a parse failure; recognized invalid units, cumulative decreases and
  backward source times are validation failures.
- Top-level `family_health` independently summarizes `water_year_fnf`,
  `water_year_index`, `ten_day_streamflow_volume_accumulation` and
  `april_july_streamflow_volume_forecast`. Every family
  reports `expected_structural_count`, `expected_available_count`,
  `current_count`, `current_partial_count`, `source_stale_count`,
  `stale_last_known_good_count`, `expired_count`,
  `source_unavailable_count`, `failed_no_data_count`,
  `successful_attempt_count`, `failed_attempt_count` and `health` as `healthy`, `degraded`,
  `outage_using_last_known_good` or `unusable`. Product 2 additionally reports
  median/deterministic coverage. `source_summary` exposes the unambiguous
  `water_year_fnf_success_count`, `water_year_index_success_count`,
  `april_july_success_count`,
  `accumulation_median_success_count` and
  `accumulation_deterministic_success_count`; it does not call a fetch-only event
  a retrieval success.
- Bootstrap with no valid prior payload requires 15/15 FNF, 3/3 index, 14/14
  expected-available product-2 median series, explicit source-confirmed MHBC1
  product-2 unavailability, all four direct metrics for all 18 product-7
  identities while active or explicit out-of-season source-unavailable states,
  and the exact validated 51-key
  schema/roster. Deterministic coverage is separate and not a bootstrap gate.
  With a valid prior payload, steady-state publication constructs all 51 records and lets
  families advance independently using current, partial, LKG, expired,
  unavailable or failed-no-data states. Ordinary outages publish degraded state;
  only unsafe structure/schema/serialization/staged validation preserves prior
  bytes without promotion.
- An accepted scheduled writer run creates the canonical path when absent.
  Absence of the file is a product-unavailable state, not an empty 51-record
  success.
- For individual major-basin polygons, the future browser contract may expose
  water-year percent of median/mean, median cumulative inflow through Day 3/5/10,
  and deterministic cumulative inflow through Day 3/5. Product-2 modes must show
  cumulative-volume wording and units; indices and generalized Colorado
  geometries remain neutral/unavailable. For absolute-volume modes, the dynamic
  domain is calculated only from current, map-eligible individual CNRFC major
  basins; indices and Colorado are excluded, zero is included, and stale,
  expired, unavailable and failed metrics are excluded. Every absolute-volume
  mode uses the same square-root transform; legend ticks stay in original kaf
  and state that the range is recalculated for each update and horizon. An
  equal-value domain uses one midpoint tone, while too small a current sample
  neutralizes the choropleth. Exact values remain in popups. Percent-of-mean and
  percent-of-median modes retain fixed percentage classes; fixed absolute-volume
  classes are not part of this contract. A popup may use `source_url` for a link
  labeled `CNRFC 10-day accumulated-volume forecast` alongside the water-year
  source link. Raw kaf must not be labeled percent of mean or normalized storm
  intensity. April-July modes may use the direct product-7 volume, percent of
  mean or percent of median, including the three index records where the
  consumer owns an applicable reviewed display polygon. Product-7 and the
  separate GLDA3 feed are
  comparable seasonal-volume products, but exact source period and mean/median labels
  must remain visible and neither consumer polygon may be described as exact RFC
  forecast-basin geometry.

### CBRFC Colorado River water-supply forecasts

- This is a separate schema-`1.0` three-record payload with product ID
  `cbrfc_major_water_supply_forecasts` and roster version
  `cbrfc-colorado-river-v1.3.0`. Its exact ordered roster is
  `CBRFC:GLDA3:APR_JUL_WSUP` / `april_july_water_supply_forecast`, followed by
  `CBRFC:GLDA3:WATER_YEAR_INFLOW` /
  `water_year_unregulated_inflow_forecast`, followed by
  `CBRFC:LKSA3:LOCAL_INTERVENING_MONTHLY` /
  `lake_mead_local_intervening_monthly_forecast`. Consumers must reject an unsupported
  schema major, duplicate/missing reviewed records, reordering, or identity
  reuse. The first two are periods for one GLDA3 location; the third is local
  intervening flow below Glen Canyon Dam, not a GLDA3 alias or total Lake Mead
  inflow. Top-level `operational_notices` reports nonblocking dashboard
  cross-check limitations and the reviewed LKSA3 source-date correction.
- For April-July, only official CBRFC `offdate`, `off50`, `offpavg` and
  `offpmed` fields are public values. The producer maps them directly to
  `forecast_issue_date`, `forecast_volume`, `percent_average` and
  `percent_median`; it never substitutes `espdate`, `esp50`, `esppavg` or
  `esppmed`. The point endpoint is authoritative; an official list row, when
  present, is a secondary identity/period/value cross-check and may lag or omit
  a newer point issue. The Lake Powell dashboard is a second official
  representation for direct forecast-volume/percent-of-mean comparison.
  Same-issue values must agree within half of the dashboard's displayed precision. Omission,
  maintenance or an older dashboard produces an operational notice without
  replacing a complete newer point record; material current disagreement is a
  validation failure.
- For water year, only the directly published forecast volume and
  percent-of-mean values from the unique semantic `Water Year` row on the official Upper Colorado
  situational-awareness page are public. They map to `forecast_volume` and
  `percent_average`. The source's `Obs to Date` value is structurally validated
  but is neither a public metric nor a semantic-publication trigger. It remains
  available through the dashboard `summary_url`. The dashboard is also this
  record's retrieval source, so the summary is explicitly not an independent
  cross-check. The source does not
  directly publish a water-year percent median, so this record has no
  `percent_median` key; consumers must not calculate, infer or substitute one.
- Both GLDA3 records preserve `source_time_precision: "date"`,
  `source_normal_term: "average"`, forecast type `Unregulated`, exact
  `source_units` and reviewed `normalized_units: "kaf"`. April-July preserves
  period `Apr 1-Jul 31` and statistic `50_percent_exceedance`; water year
  preserves period `Water Year` and statistic `official_full_forecast`.
  Consumers must not invent a midnight/timestamp, calculate percentages or
  volumes, collapse the two periods, or treat retrieval/excluded-page changes as
  a new official issue.
- The LKSA3 record preserves `source_identifier: "LKSA3 QCMPLCM"`, issue-date
  precision, exact source units `KAF`, normalized units `kaf`, source term
  `median`, period `MONTHLY OUTLOOKS`, and statistic label
  `ESP 50% EXCEEDANCE`. It contains exactly 12 consecutive items beginning in
  the issue month. Every item supplies `raw_forecast_month_label`, exact
  `forecast_month`, direct `forecast_volume`, direct `percent_median`, the exact
  source statistic and `%Med` labels, date-override applied/ID/reason/evidence/
  prior-issue fields, `valid_from`, `valid_through`, item `status`, `value_origin`,
  `stale_since`, `missing_reason`, and separate metric states for volume and
  percent median. There is no record-level aggregate volume/percentage and no
  source-selected active-month flag. Consumers select an explicit month and
  must never sum the series into a seasonal or annual forecast. Before its month
  begins an item is `not_yet_valid`, popup eligible and not map eligible; only
  the current month can be map eligible, subject to source freshness.
- Blank April-July `offdate` with official zero sentinels is source-confirmed
  unavailable. A wholly blank/sentinel water-year row is likewise unavailable;
  a partially missing row is invalid. A directly published, validly dated zero
  remains zero. Null is never coerced to zero. Every public display metric has
  its own state and uses the same current/current-partial/source-stale/LKG/
  expired/unavailable/failed-no-data meanings defined above. LKSA3 additionally
  rejects any missing, duplicate, nonconsecutive or year-regressing month,
  malformed `%Med`, unknown unit/statistic or ambiguous identity, except for one
  reviewed rule. For the exact July 1, 2026 source, the raw `January 2026` row is
  published as `2027-01` only when the exact 12-month sequence otherwise holds
  and the immediately preceding June 1 official archive uniquely confirms
  January 2027. Override ID
  `CBRFC_LKSA3_LOCAL_JANUARY_ROLLOVER_2026`, reason, evidence URL and prior issue
  date are preserved; values, order, issue, units and percentages do not change.
  All other rollover cases fail validation.
- Each family is retrieved, validated and reconciled independently. Bootstrap
  may proceed when any family establishes valid official data; the others remain
  explicit structural failed/unavailable records. Bootstrap fails when no
  active family establishes data. In steady state, failure of any source may
  retain only that record's validated prior provenance and does not erase or
  invalidate either other family. All-products failure with a valid prior emits
  an honestly degraded three-record candidate rather than marking old data
  current.
- The reviewed GLDA3 stale threshold is 40 calendar days after each official
  issue date, reflecting their monthly official issue cadence. April-July metrics
  expire at August 1 00:00 America/Los_Angeles for the water year. Water-year
  metrics remain valid through September 30 and expire at October 1 00:00.
  LKSA3 uses its own independently configured 40-day threshold, based on the
  current product archive's approximately monthly cadence; archived years may
  include mid-month updates. Every LKSA3 item expires at the first Pacific
  midnight of its following month and remains popup-only provenance thereafter.
  The year-round series does not inherit either GLDA3 record expiry. Retrieval,
  generation, commit and Pages times do not extend freshness or validity.
- Every record supplies exact role-labeled `source_url`, `retrieval_url`,
  `summary_url` and `archive_url`; the producer constructs no URL from consumer
  identifiers. GLDA3 year-specific URLs use the validated record water year,
  not runner time. Reclamation reservoir-operations links are intentionally
  excluded and belong in BRIM's separate related-links registry.
  `CBRFC:GLDA3:APR_JUL_WSUP` uses the `espgraph_hc.html?id=GLDA3&year=<WY>`
  graph, `espgraph_data_hc.py?id=GLDA3&year=<WY>` point source, `dash/lp.php`
  summary and Upper Basin Apr-Jul archive. The water-year record uses
  `dash/lp.php` for source/retrieval/summary and the Upper Basin Water Year
  archive. LKSA3 uses current `espaz_lml/lakemead.txt` for source/retrieval,
  the Special Forecast Products page for summary and the Lake Mead Local
  archive.
- The canonical path is absent until its first accepted writer run. Its daily
  08:14 Pacific workflow, three family-health entries and publication transaction
  are independent of CNRFC. Unsafe roster/schema/serialization/staged validation
  preserves prior CBRFC bytes and never blocks or rewrites CNRFC. The payload has
  no geometry, coordinates, HUC, manifest or compatibility path. The consumer
  owns reviewed display geometry and must not describe it as exact CBRFC
  model-basin geometry.
- The official structured request for total Lake Mead (`LKSA3`) currently
  returns literal `false`, and the reviewed official list has no total row.
  Consequently the roster has no `TOTAL_UNREGULATED_INFLOW` key. Consumers must
  not derive one from GLDA3, local flow, releases, reservoir conditions or
  storage change. Revisit this only when CBRFC publishes a direct, dated period,
  volume, unit and statistic contract.

### CoCoRaHS precipitation

- Separate CA and CONUS GeoJSON products are both canonical.
- Consumer identity: station number or stable fallback identity.
- Core concepts: coordinates, station name, precipitation/trace indicator,
  units, observation time and station URL.
- `stationName` remains a required non-empty string after trimming; null,
  NA/NaN-like, empty, whitespace-only, numeric, or fabricated fallback names do
  not satisfy the feature contract.
- After latest-report selection and before the CA/CONUS split, the producer may
  omit up to 10 underlying observations lacking a usable station name. Eleven
  or more fail candidate construction. The run-wide omission count is repeated
  in both canonical summaries and their matching GeoJSON metadata; bounded
  station/report identifiers are build diagnostics, not public feature fields.
- Units are currently English; precipitation is treated as an approximate
  prior-24-hour station report ending at that station's time.
- Station reporting times vary; one layer-wide observation window must not be
  inferred.

### Delta operations

- The exact four producer paths remain `docs/data/delta_ops_daily_summary.json`,
  `docs/data/delta_ops_daily_summary_features.geojson`,
  `docs/data/delta_ops_daily_summary_summary.json` and
  `docs/data/delta_ops_x2_reference.geojson`. No consumer input is removed.
  Feature identities, static geometry, units and derived calculations remain
  stable. Strict validation covers the 17 consumed source fields and seven
  derived fields; it does not fill missing required observations with zero.
- Additive `source_kind:string` (`pdf` or `email`) and `review_only:boolean`
  appear on operational features, compact summary and parsed metadata. Static
  X2 reference properties remain unchanged. Production rejects review-only
  candidates. Verified email additionally has
  `source_authentication: "dkim-rsa-sha256-full-body"` on those same surfaces;
  PDF and review output omit it. This is signer verification, not a Google
  receiver verdict or proof of an unforwarded delivery. The method string alone
  cannot authorize a product: private evidence binds preparation, then the
  controlled job's exact hash-bound artifact carries that validated result.
- The heading supplies `report_date`; available X2 is the previous calendar
  day. `report_date_source`, `x2_position_date_source` and `parser_note` identify
  the actual PDF/email representation. Email `source_url` is the public DWR
  attribution page, never a private message URL or a claim that PDF was used.
  One build instant supplies UTC/Pacific times; the Pacific date controls the
  seven-day age ceiling and future-date rejection.
- The 09:30 and 10:30 `America/Los_Angeles` workflow opportunities govern
  acquisition, including the default PDF/fallback route, every day through
  PST/PDT. The already-current precheck can skip the second acquisition. This
  cadence does not change report dates, scientific validity, freshness limits
  or same/older-report publication no-ops and does not enable Gmail. Mailbox
  arrival and subject-labelled dates must not replace the report heading date;
  scheduled/job times do not establish a new publication or consumer freshness.
- Numeric zero, signed and approximate source values keep their scientific
  meaning. Annotated `% Inflow Diverted` remains a percentage, without joining
  annotation digits or scaling a fraction. An explicit positive whole-day
  duration yields `percent_<N>day_avg` units, including the established
  `percent_3day_avg` for three days. A bare percentage uses `percent`.
  The display label preserves the reported duration. Status
  text retains a null numeric representation. No individual fields are blended
  across reports. Duplicate agreement, scientific conflict, malformed-date
  barriers and incomplete scans follow the [whole-report policy](PRODUCTS.md#3-delta-operations).
- New candidates pass strict validation. Historical prior-only tolerance permits
  comparison with legacy provenance/percentage defects, never weaker new output.
  Same/older dates remain publication no-ops, including manual attempts; invalid
  preparation or staged data retains the last accepted complete set. An explicitly
  requested canary never publishes, even after a successful Gmail build.
- Private-consumer acknowledgment of additive provenance and percentage display
  remains required before coordinated release. Offline producer tests do not
  establish private-consumer acceptance or live hosted compatibility.
- Canonical consumer inputs are operational features, human summary and X2
  reference GeoJSON.
- Feature keys, numeric/raw values, labels, units, report date and source URL
  are contract-sensitive.
- Current display units include cfs, km, TAF, KAF/day and percentages.
- The summary's `x2_position_km:number|null` and X2 feature's
  `value_numeric:number` are the reported km threshold, including decimals.
  For inequalities, the threshold supplies the existing nearest-reference map
  position; it is a bound, not an exact observation or a fabricated midpoint.
- Additive `x2_position_relation:string|null` in the summary and parsed-values
  metadata, and `x2_position_relation:string` on `x2_position_current`, retain
  `=`, `<`, `>`, `<=`, `>=`, `≤` or `≥`. Whitespace within ASCII operators is
  normalized; Unicode operators are retained. Existing consumers can continue
  reading the numeric fields without requiring the additive relation field.
  Inequality `value_raw` and `label_text` retain the relation and decimal text;
  equality keeps the existing raw/label form. Missing/malformed X2 has null
  summary value/relation and no X2 feature, never a substituted zero.
- `delta_ops_daily_summary.json` is not a current registry entry and must be
  treated as producer/QA metadata or compatibility output until ownership is
  decided.

### GFS and HRRR wind

- The manifest is the canonical entry point.
- Each usable entry needs a valid-time concept and a relative product URL.
- Each selected JSON product needs paired U/V records with compatible grid
  headers, reference time, forecast hour and equal-length data arrays.
- Record units are m/s; BRIM derives display mph.
- GFS current consumption targets Current and +24 hours.
- HRRR targets Current, +6 and +12 hours and accepts a maximum 2.1-hour target
  error.
- Latest JSON and summary files are compatibility outputs, not the current BRIM
  selection mechanism.

### NBM wind guidance

- The manifest is the canonical entry point.
- Usable entries need cycle, forecast-hour/valid-time, and relative URL
  concepts.
- GeoJSON points provide wind/gust p10, p50 and p90 in mph plus direction.
- BRIM targets +6, +12, +24 and +48 hours with a maximum 3.1-hour target error.
- Percentile ranges are guidance ranges, not formal confidence limits.

### ASOS/AWOS observed wind

- GeoJSON is the current observation product; summary and manifest provide
  status/metadata.
- Required concepts include station ID, coordinates, observation time, age,
  speed, gust presence/value, direction and source.
- Current serialized units include knots, mph and m/s.
- The current official producer is RTW019. Integration-only RTW020 station
  enrichment is not part of the current contract.
- Consumer age presentation distinguishes recent, caution and stale
  observations; producer manifest stale threshold is two hours.

### USGS streamflow

- GeoJSON and summary are canonical.
- Consumer identity: USGS site number.
- Drawable current-value concepts: discharge in cfs or gage height in feet,
  with observation time/age.
- BRIM excludes features that have neither a current discharge nor stage.
- Product stale flags use 6-, 24- and 72-hour discharge bands.
- New generations require latest discharge at 100 distinct indexed sites.
  An observed zero counts. Stage-only and missing sites keep their index entries.

### USGS groundwater

- GeoJSON and summary are canonical.
- Consumer identity: USGS site number.
- Core concepts: latest water level in feet below ground/land surface,
  measurement time/date/age, source, status and official links.
- Source units and vertical datum must not be silently normalized away.
- BRIM uses 90-day, one-year and two-year age bands and distinguishes API
  measurements from index fallback.
- The latest measurement has its own observation date. Use that date for its
  age and plotted water year. Historical annual means and their historical
  cutoff describe a separate series. Optional history fields enrich popups. Their
  absence must still allow the latest-only layer to load.

### Pages integrity for SCAN and snow-pillow SWE

For Pages-only delivery, start at `https://dbo99.github.io/brim-live-data-feeds/`
with `data/scan_soil_moisture_release.json` or `data/snow_pillow_release.json`.
Use the corresponding five or four core paths in [PRODUCTS.md](PRODUCTS.md)
relative to `docs/`. Optional historical context stays separate.

Require the exact `brim-pages-release-1` schema, product ID, sorted member
paths, byte counts and SHA-256 values. The record uses compact JSON with
recursively sorted ASCII keys, safe integers and one final LF. Its
`generation` hashes the same encoding without that field or the LF.
Check each member's original bytes within existing size limits before
decoding. Verify scientific content and the record's `data_time` against
the final summaries. SCAN uses a null `provider_state`. SWE carries the
final provider actions, fetch and QA statuses and included states.

Use SCAN build chronology and SWE's per-provider observation date, build
time and equal-key digest checks. Certification time and generation cannot
advance observations. Preserve accepted zeros, gaps and water-year rules.
Trust the HTTPS Pages origin and controlled producer for publication identity
and history. Hashes detect inconsistent bytes but cannot establish ancestry,
independent authenticity or global newestness.

Reject host changes and mixtures of incomplete generations. On incoherence
allow at most one complete recheck within existing deadlines and budgets.
Keep the last accepted bundle or accurately labeled embedded fallback when
a coherent set is unavailable, including before first publication. Do not
fall back to API or raw-content hosts. Live readiness requires separate
verification of served bytes and reader behavior.

### SCAN soil moisture

The shared three-network interface remains the SCAN application target. Verify
its current-only reader separately from the established SCAN display. Producer
HTML fields grant no authority to reactivate a legacy controller.
The five-file producer shape is preserved; the two summaries add the optional
`source_cutoff_date` retained-date ceiling, separate from observed coverage.
A numeric `sms_pct` proves neither
source quality nor admission to a shared `Observation`: retain raw evidence
separately and withhold an admitted display value when provenance, identity,
source-specific quality or consumer admission is unresolved. This includes
numeric low-percent readings; no new numeric threshold is defined here.

The existing DAILY formatter preserves agency dates and assigns its documented
daily timestamp; that timestamp is not a retrieval clock. The producer averages
same-depth sensors and retains sensor IDs/counts. It preserves zero and drops
missing values after source parsing; it does not expose a per-value quality flag
or authenticated per-row retrieval clock. Do not invent either. Generation time,
source-date coverage and consumer admission remain distinct. All 128 historical
reference joins remain unverified; neither seven-WY nor nine-WY context may be
substituted as an accepted current reference. Current-only projection must omit
unverified context, including prebuilt historical popup fields.

- Latest GeoJSON is required for the live layer.
- Current-WY trace, depth style, daily percentile, monthly and fallback CSVs
  provide optional context.
- Station/depth keys, observation date/time, soil-moisture percent and depth in
  inches are contract-sensitive.
- Failure of optional context should not convert a valid latest product into a
  failed latest layer.
- The daily trace advances with the feed. The separately released monthly file
  contains actual same-depth monthly medians (at least five valid daily
  composites) and historical statistics. Check the last supported month for each
  station/depth, valid-day count and open-month cutoff independently.

<a id="snotel-sms-current-wy-snapshot-inactive"></a>

### SNOTEL SMS current-WY successor pair

Both `docs/data/snotel-sms/index.json` and `docs/data/snotel-sms/current-wy.json`
are public. The retained first generation and a native successor have been
published. A November 25 compatibility check found that the tested reader
accepted the first index and rejected the successor. Verify the intended reader
against the actual generation. Keep any retained last-good generation dated.

Provider settlement changes admission history only. Consumers still verify
the dated index target and both delivered files. A current daily trace does
not refresh separately preprocessed monthly observations or historical references.

Index generation, ending-year WY, predecessor and the single target's byte count
and SHA-256 must agree. Product generation is its canonical content digest before
adding the generation field; it is not a future Git commit SHA.

Each sensor preserves `sensor_identity`, `station_triplet`, SMS `element_code`,
signed `height_depth`, `ordinal`, `duration=DAILY`, `period_ref=END`,
`unit_native=pct` and its metadata digest. There is no averaging, display-depth
substitution, clamping or percent conversion. Provider date D and source timestamp
D+1 08:00Z are separate fields under fixed GMT−08, independent of DST.

The product declares `day_columns`, `record_columns`, `presence_fields` and
`evidence_columns`; array positions are versioned and validated, not inferred.
A day holds provider date, source timestamp, admission, last-admitted numeric
record, latest native record and latest query evidence index. Native records hold
value, original value, presence bits, QC/QA/original-QC, native observation state,
element scientific-digest index and acquisition-evidence index. Presence bits map
exactly to `value`, `origValue`, `qcFlag`, `qaFlag`, `origQcFlag`; absent and null
remain different. Provider `date` is always present. Unknown native row fields
fail disclosure validation. Flags are at most 64 UTF-8 bytes and 64 canonical JSON
content bytes (escaping included, enclosing quotes excluded), without control
characters; finite numeric JSON representations are at most 32 bytes. Oversized
fields fail; they are never shortened, rounded or replaced.

Evidence tables resolve entirely inside the two-file product: exact station,
query interval, retrieval UTC clock, response/receipt/request hashes, consumed
body bytes, pinned metadata and adapter version. Exact requests can be rebuilt
from the interval and sensor membership, with original/suspect/flags requested.
Element digests retain scientific equality without publishing arbitrary metadata
dictionaries. Digests do not recover raw bytes or independently authenticate NRCS.
Compact prior import therefore requires an independently verified committed
product/manifest/hash binding in addition to structural and semantic validation.

Numeric zero remains a numeric observation. Native `OBSERVED` with suspect QC is
withheld; explicit missing, original-only suspect, no-numeric suspect, omitted
dates and complete-valid-empty queries remain distinct. A later nonnumeric result
retains any prior admitted value with its original evidence, separately from the
latest outcome. Consumers must not display that retained value as freshly observed.
`NO_DATA_CHANGE` and `ACCEPTED_REVISION` use the shared source-science comparison;
a new retrieval can advance query provenance without revising science. Failed,
incomplete or unqueried required stations cannot produce a replacement product.
Last-good remains unchanged and is not made current by a build clock.

Routine refreshes cover one current WY only. At rollover, an older product may
remain last-good with its actual year and coverage, but its observations are never
copied to the new year's rows or labeled current. A predecessor binding establishes
publication lineage only. `annual_maintenance` records the season end, unfinished
tail and separate Dave-directed maintenance policy. Query-accounted positions are
not promises of numeric values or a complete year.

The public pair uses the released native catalog and compact evidence projection.
Reader acceptance requires decoding the selected generation and its statuses.
Record it independently of main and Pages publication.

The Phase B runner does not change these arrays or scientific states. Its private
operational result distinguishes `DISABLED`, `NO_ELIGIBLE_INTERVAL`, `HELD` and
`CANDIDATE_READY`; only the last can supply a validated replacement. Source-check
time, latest admitted measurement timestamp, candidate generation and committed
publication acknowledgment are separate facts. `science_changed=false` does not
mean query provenance or latest missing/withheld status was unchanged. A valid
stale publication no-op preserves the authenticated newer product and is not an
acknowledgment that the older candidate was newly published.

Consumer acceptance must cover native array decoding, retained-value age, latest
nonnumeric status, explicit year/coverage and rollover with an older last-good
generation. A new build or completed source check must never make old observations
look current. The optional provisional year-end bundle is outside live ownership;
its manifest cannot certify complete September 30 coverage or finalized reference
eligibility. No consumer switch, second live trace or reference policy changes here.

### Snow-pillow SWE

- Latest GeoJSON is required for the live layer.
- The daily current-WY trace and historical context are optional enrichments.
  The separately released monthly file includes actual station SWE means
  (at least ten valid observing days) and historical reference statistics. Verify
  the latest supported month, valid-day count and open-month cutoff per provider
  and station. Keep measured zero, missing days, sensor class and reference
  period distinct.
- Station identity, provider, latest SWE in inches, observation date/age,
  source-element class and staleness class are contract-sensitive.
- BRIM freshness classes are 0–2, 3–7, 8–21 and greater than 21 days.
- CDEC adjusted element 82 is preferred; element 3 has a limited tail/fallback
  role that must remain visible.
- `live_provider_key` distinguishes `nrcs_snotel` from `cdec_snow_sensor` in
  both latest and trace rows. When exactly one provider fails retrieval or QA,
  the producer may combine fresh rows from the healthy provider with validated
  prior rows for the failed provider.
- Carried-forward provider rows retain all prior observation dates, values,
  source classifications and row-level build/fetch fields. The new combined
  summary build time does not make those station observations newly observed.
- Latest and trace summaries expose additive `refresh.mode`,
  `refresh.build_time_utc`, `refresh.last_known_good_provider_data_preserved`,
  and provider-keyed fetch/QA/action/count/failure metadata. Consumers must
  continue tolerating additive summary members.
- Both-provider failure, invalid prior products, or unavailable valid prior rows
  for the failed provider produces no replacement product.
- Failure of optional context should not invalidate a usable latest layer.

### Winter Storm Levels

- Version 1 requires `publication_time_utc` to be JSON null because the builder
  runs before the Git commit, push, and Pages deployment. Consumers must not
  interpret retrieval or build time as publication time.
- A bootstrap bundle is one complete current 41-target cycle (f001 plus f006
  through f240 every six hours) with an active target. A genuinely newer mature
  bundle has exactly two complete cycles and 82 targets. The precise legacy
  11-lead state is accepted only for one-time migration. If any other prior
  retained state cannot be strictly validated and copied, the producer fails
  and retains the prior canonical
  bytes rather than publishing a one-cycle degradation.
- Load only
  `docs/data/winter-storm-levels/winter_storm_levels_manifest.json`, require
  product ID `winter_storm_levels` and a supported contract major, then resolve
  relative target paths from that manifest. Directory listing, newest filename,
  file modification time, retrieval time, and Git time are not selection rules.
- Prefer the newest cycle for overlapping valid times and only display a target
  while the current time lies between its `valid_from_utc` and
  `valid_through_utc`. Expose source cycle and valid time separately in Pacific
  Time while retaining UTC for calculations.
- Recompute `current`, `delayed_but_usable`, `stale_last_known_good`, and
  `expired` from the manifest thresholds. Stale LKG may remain visible only with
  explicit warning; expired targets must not remain an active map layer.
- Treat `level_ft_msl` as a modeled NBM snow-level elevation in feet above mean
  sea level. Do not relabel it as surface temperature, freezing level, snow
  depth, snow accumulation, or observed precipitation type. Display the source
  definition and modeled-transition caveat. The producer derives contour
  linework from the full native buffered NBM crop and applies only clipping,
  coordinate transformation, and deterministic serialization cleanup; modeled
  elevations, source identity, cycle, valid time, and forecast lead remain
  unchanged. Mathematical line simplicity is diagnostic, not a consumer or
  publication requirement for these display LineStrings.
- A GeoJSON target must be a nonempty WGS84 LineString FeatureCollection within
  the manifest domain, with finite coordinates and the required stable feature
  properties. A missing level or missing feature is not numerical zero. Reject
  nonfinite coordinates, unsupported units/datum, time disagreement, missing
  target, or checksum mismatch without crashing unrelated layers.
- The public producer does not ship a terrain surface. Where a contour height is
  below local terrain, explain it as a transition at/near the surface; do not
  calculate or display a below-ground depth from this product alone.
- The private integration is additive and separate. No private source is copied
  into this repository, and no consumer change is required to validate this
  public producer. Guarded producer scheduling is independent of the later
  consumer release, which remains a separate coordinated maintainer decision.

### NBM QPF

- Load only `docs/data/nbm-qpf/nbm_qpf_manifest.json`, require supported public
  schema `1.0.0` and product ID `nbm_qpf`, then resolve exact target paths from
  the manifest. Never select by directory listing, filename sorting, Git time,
  or object modification time.
- Require one explicitly labeled bootstrap cycle or exactly two complete steady
  cycles in newest-to-oldest order. Each cycle must contain all 40 unique locked
  leads from f006 through f240 every six hours. Every target must agree on cycle,
  preceding-six-hour accumulation, valid time, source identity, units, bounds,
  dimensions, palette, numeric encoding, both hashes, and state binding.
- Render the fixed EPSG:3857 raster within WGS84/Leaflet bounds
  `[-130, 30, -112, 44.5]`. It is deterministic NBM Core surface APCP for a
  six-hour accumulation, displayed in inches. Transparent means NoData or less
  than 0.01 inch; it does not imply an observed dry condition.
- For selected-frame numeric inspection, decode the gzip application payload as
  exactly 1,055,520 headerless bytes, then little-endian uint16 in row-major
  north-to-south, west-to-east order. Apply `inches = stored * 0.001`; 65535 is
  NoData. Do not send or require HTTP `Content-Encoding: gzip` for this file.
- Recompute freshness from `cycle_utc`, not generation, retrieval, commit or
  Pages time. Missing, expired, checksum-invalid, undecodable, wrong-sized,
  mixed-cycle or incomplete state is unavailable and must not be silently
  replaced by filename discovery.
- The public feed is seeded and the private consumer is prepared for the
  additive f240 and numeric fields. This remains native preceding-six-hour QPF;
  it does not define a cumulative or total-QPF product.

## Compatibility and fallback

There is no repository-wide, versioned compatibility policy today.

Current compatibility behavior includes:

- GFS and HRRR latest JSON/summary outputs retained beside manifests.
- ASOS latest, summary and manifest retained together.
- Browser retention of a previously displayed HRRR/NBM field after a selected
  entry fails.
- Static/manual SCAN and snow context fetched beside scheduled outputs.
- Snow provider-level carry-forward: one healthy provider can refresh while the
  other provider's validated prior latest and current-WY trace rows remain
  unchanged, with summary-level partial-refresh status.

These behaviors are current implementation, not an indefinite support
guarantee. Before removing or renaming any path, identify all consumers,
announce the replacement, support an overlap period where practical, and
verify private BRIM against both old and new contracts.

## Breaking change sequence

A breaking change includes a removed/renamed path or field, incompatible type,
changed root structure, altered coordinate order/CRS, incompatible units,
changed null semantics, changed timestamp meaning, removed manifest entry, or
meaningful payload expansion.

Required sequence:

1. Describe and version the proposed contract.
2. Produce it at a nonproduction path or artifact.
3. Add and test private BRIM support without removing old support.
4. Exercise current, stale, empty, malformed and missing cases.
5. Validate both contracts where fallback matters.
6. Review producer and consumer changes together.
7. Merge in an order that preserves the old official consumer.
8. Switch the official path only after the repository maintainer explicitly
   approves publication.
9. Retain or retire compatibility output deliberately and document the date.

No producer-only merge should place a breaking schema on an official path
before the consumer can accept it.

## Future common contract envelope

A later additive envelope should be able to represent:

- product ID/name and schema version;
- producer repository, workflow and commit;
- provider/upstream source;
- retrieval, observation, model initialization, valid, build and publication
  times as separate nullable fields;
- format, compression, CRS, units and spatial domain;
- record count, payload bytes and checksum;
- QA/freshness status and stale threshold;
- publication path, fallback product, attribution and known limitations.

Product-specific details should remain in a nested object or entry array rather
than forcing all families into misleading common fields. JSON Schemas should
be proposed and tested in a separate producer-consumer migration; this
documentation change creates none.

## Conflict resolution

When evidence disagrees:

1. Workflow and producer code describe current producer behavior.
2. Tracked manifests/products describe current serialization.
3. Private BRIM registry/helper code describes current consumer acceptance.
4. This document describes the intended shared interface and must be corrected
   when it disagrees with those facts.

Documentation does not silently override implementation, and implementation
does not make an undocumented breaking change acceptable.

### SCAN/SNOTEL synthetic hosted qualification

The selected-source integration and nonpublishing Linux test route are documented
in [Soil SMS hosted qualification](SOIL_SMS_HOSTED_QUALIFICATION.md). This does not
activate acquisition/publication, release real SNOTEL catalog data, or resolve
the held history joins. Production and consumer readiness remain separate.


## Lean private V2 preview boundary

The lean range candidate is not a public product URL or an activated BRIM
consumer. A `dendra-private-range-preview-2` document carries V2 cells with
separate `current`, `last_candidate` and `latest_attempt` fields. An empty,
failed, held or unqueried attempt cannot turn an old candidate into a current
value. Excluded streams belong in a distinct disposition record, not invented
date cells. P1 object references must be expanded and hash-verified before use.

Native Average samples retain the 08:00 UTC target, original source timestamp,
fixed UTC-08 source date and unknown support interval. They are neither
instantaneous observations nor whole-day arithmetic means. Percent uses ×1;
resolved VolumetricWaterContent uses ×100. Nullable depth, genuine zeros,
complete-empty gaps and absent provider-quality claims remain explicit.
`CANDIDATE_NOT_ADMITTED` and `publication_eligible=false` remain binding.

A private family review manifest may group these unchanged cells and their
dispositions; it does not establish historical-reference admission, percentile
ranks, public compatibility or application support. Source-only integration,
manual saved-input QA, real hosted acquisition and eventual versioned public
publisher/consumer cutover are separate release decisions.

### Dendra individual dated observations

Resolve `data/dendra-sms/current-wy/current.json` relative to the Pages root.
Hash the referenced manifest before reading it. Resolve its shard paths relative
to the pointer directory and verify every length and SHA-256. For generation
`19a2b8741a1c5e81b5c2369145ef5e8753da722487b5441227e0e4f86457fb06`,
display only records with `value_status=ADMITTED_DATED_POINT`. This authorization
applies to individual dated points on November 16 and 17, 2026. The native
`CANDIDATE_NOT_ADMITTED` and `publication_eligible=false` flags retain their
original meanings. Every stream's `current` is null.

Match the exact station and stream identifiers, collection-time depth,
orientation and units. Take coordinates only from the matching manifest locator.
Preserve all nine family entries and enable only CDFW for this generation.
Use the original 08:00 UTC timestamps and native Percent values at multiplier one.
Provider Average has unknown support interval and timestamp position. The provider
gave no quality claim. Render separate points. Deployment continuity, hardware
serial, present-day conditions and historical percentile rank remain unknown.
