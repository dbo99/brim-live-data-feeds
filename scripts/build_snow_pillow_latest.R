# ==== build_snow_pillow_latest.R ============================================
## SWE027:
##   - Preserve required GeoJSON property keys that serialize as null for every
##     feature, using the prospective in-memory column types during validation.
##   - Keep prior carry-forward validation distinct from staged-output
##     serialization and combined-QA validation.
##
## SWE026:
##   - Attempt AWDB/SNOTEL and CDEC independently.
##   - When exactly one provider fails retrieval or provider QA, validate the
##     four current local products and carry that provider's prior latest/trace
##     rows forward unchanged while refreshing the healthy provider.
##   - Refuse both-provider failure or partial refresh without valid prior rows.
##   - Add summary-level refresh metadata and stage/validate the complete output
##     set before replacement.
##
## SWE025:
##   - Join station/day fixed and rolling median-normal denominators from
##     data/input/snow_pillow_swe_normal_medians.csv into latest GeoJSON.
##   - Compute compact percent-of-median fields for popup text only; map colors
##     and Plot B ribbons remain tied to the POA percentile context products.
## SWE020b
##   - Prefer CDEC SNO ADJ / sensor #82 for CDEC SWE latest/current-WY feed.
##   - Allow SNOW WC / sensor #3 only as a limited raw tail after the
##     latest valid #82 value, default 21 days; do not use #3 to fill older
##     gaps in the adjusted record.
##   - Carry selected source fields into latest GeoJSON and current-WY trace so
##     popup text and delta math are explainable.
## SWE019
##   - Add live/latest implausibly-high SWE filtering to match historical
##     context QC and keep bad CDEC sensor spikes out of current-WY traces.
##   - Add stronger seasonal QA guardrails and publish the active QA thresholds
##     in the summary JSON for easier future checks.
## SWE018a
##   - Use direct CDEC JSONDataServlet fetch first and keep sharpshootR as a
##     quiet one-attempt fallback. This avoids repeated sharpshootR HTTP/URL
##     failures/spam on GitHub Actions when the public JSON endpoint itself
##     is available.
## SWE018
##   - Harden provider fetches with curl-based retries, AWDB chunk fallback,
##     CDEC direct-JSON fallback, and pre-write QA guardrails so partial
##     provider outages fail before publishing degraded feed files.
##
## SWE008a
##   - Trim unused top-level dependency tidyr from script; keep CDEC querying
##     through sharpshootR because the GitHub Action runtime is acceptable.
##
## SWE008
##   - Add 7-day SWE delta for future recent-change map mode.
##   - Ensure both 3-day and 7-day deltas are carried into the latest GeoJSON.
##   - Retain SWE004b negative-SWE cleanup.
##
## SWE007
##   - Add 3-day/72-hour SWE delta field for future recent-change map mode.
##   - Retain SWE004b negative-SWE cleanup.
##
## SWE004b
##   - Treat negative provider SWE values as invalid/missing so summer or
##     sensor-artifact values do not become "unknown" latest statuses.
##   - Add summary QA counts for invalid negative SWE rows that were excluded
##     from the latest/trace products.
##   - Retain SWE004a join-name and tidyselect deprecation fixes.
##
## SWE022
##   - Add AWDB/SNOTEL preflight to fail fast when AWDB connectivity is down.
##   - Suppress 1-, 2-, 3-, and 7-day SWE deltas for stale latest values so
##     recent-change map modes mean recent change relative to a current/recent
##     observation, not change relative to old best-available tail data.
##   - Add summary counts for stale-delta suppression and AWDB preflight status.
##
## PURPOSE:
##   Build the first browser-facing BRIM Ops Live snow-pillow / SWE feed files.
##
## DESIGN:
##   - Run from the local `brim-live-data-feeds` repo.
##   - Read the clean station index exported by BRIM:
##       data/input/snow_pillow_station_index.csv
##   - Fetch current-water-year daily SWE values for:
##       * USDA NRCS / SNOTEL via AWDB REST element WTEQ
##       * CA DWR / CDEC snow sensors via SNO ADJ / sensor #82, with SNOW WC /
##        sensor #3 used only as a limited recent raw-tail fallback
##   - Write small browser-facing files under:
##       docs/data/
##   - Build and validate all four prospective files in a same-directory
##     staging area before replacing the tracked outputs.
##
## IMPORTANT DATA RULES:
##   - Do not assume missing SWE means zero.
##   - A true zero is reported only when the provider returns a numeric 0.
##   - Missing/stale/no-valid-current-WY values are carried as explicit status
##     classes so summer CDEC/SNOTEL behavior is honest rather than implied.
##   - Dates are daily observation dates and are displayed as friendly local
##     dates. No raw UTC/Z timestamps are shown in browser-facing fields.
##
## OUTPUTS:
##   docs/data/snow_pillow_latest.geojson
##   docs/data/snow_pillow_latest_summary.json
##   docs/data/snow_pillow_current_wy_trace.csv
##   docs/data/snow_pillow_current_wy_trace_summary.json
## ============================================================================

# ==== 1. Repo sanity check ===================================================

if (!dir.exists("data/input") || !dir.exists("docs")) {
  stop(
    "Run this script from the brim-live-data-feeds repository root.\n",
    "Expected folders data/input/ and docs/ were not found."
  )
}

# ==== 2. Packages ============================================================

required_pkgs <- c(
  "dplyr",
  "purrr",
  "readr",
  "tibble",
  "stringr",
  "lubridate",
  "jsonlite",
  "curl",
  "sharpshootR"
)

missing_pkgs <- required_pkgs[!vapply(required_pkgs, requireNamespace, logical(1), quietly = TRUE)]

if (length(missing_pkgs) > 0) {
  stop(
    "Missing required R packages: ", paste(missing_pkgs, collapse = ", "),
    "\nInstall them before running build_snow_pillow_latest.R."
  )
}

suppressPackageStartupMessages({
  library(dplyr)
  library(purrr)
  library(readr)
  library(tibble)
  library(stringr)
  library(lubridate)
  library(jsonlite)
  library(curl)
  library(sharpshootR)
})

source("scripts/snow_pillow_partial_refresh_helpers.R", local = TRUE)

# ==== 3. Paths and user-facing switches =====================================

STATION_INDEX_CSV <- file.path("data", "input", "snow_pillow_station_index.csv")
IN_NORMAL_MEDIANS_CSV <- file.path("data", "input", "snow_pillow_swe_normal_medians.csv")

OUT_DIR <- file.path("docs", "data")
dir.create(OUT_DIR, showWarnings = FALSE, recursive = TRUE)

OUT_LATEST_GEOJSON <- file.path(OUT_DIR, "snow_pillow_latest.geojson")
OUT_LATEST_SUMMARY <- file.path(OUT_DIR, "snow_pillow_latest_summary.json")
OUT_WY_TRACE_CSV   <- file.path(OUT_DIR, "snow_pillow_current_wy_trace.csv")
OUT_WY_TRACE_SUMRY <- file.path(OUT_DIR, "snow_pillow_current_wy_trace_summary.json")

## Local browser-display time zone. Observation values are daily, but feed
## build-time labels should still be user-friendly for BRIM users.
LOCAL_TZ <- "America/Los_Angeles"

## Current-water-year fetch window. This supports the popup trace and lets the
## latest-status logic distinguish true reported zeros from missing summer data.
TODAY_LOCAL <- as.Date(Sys.time(), tz = LOCAL_TZ)
CURRENT_WY <- {
  yr <- as.integer(format(TODAY_LOCAL, "%Y"))
  mo <- as.integer(format(TODAY_LOCAL, "%m"))
  if (mo >= 10L) yr + 1L else yr
}
DEFAULT_WY_START <- as.Date(sprintf("%d-10-01", CURRENT_WY - 1L))

FETCH_START_DATE <- as.Date(Sys.getenv("SNOW_PILLOW_FETCH_START_DATE", unset = as.character(DEFAULT_WY_START)))
FETCH_END_DATE   <- as.Date(Sys.getenv("SNOW_PILLOW_FETCH_END_DATE", unset = as.character(TODAY_LOCAL)))

## Optional development limit. Keep unset for the real feed.
STATION_LIMIT <- suppressWarnings(as.integer(Sys.getenv("SNOW_PILLOW_STATION_LIMIT", unset = NA_character_)))

## Provider request controls.
REQUEST_PAUSE_SEC <- suppressWarnings(as.numeric(Sys.getenv("SNOW_PILLOW_REQUEST_PAUSE_SEC", unset = "0.08")))
if (is.na(REQUEST_PAUSE_SEC) || REQUEST_PAUSE_SEC < 0) REQUEST_PAUSE_SEC <- 0.08

AWDB_CHUNK_SIZE <- suppressWarnings(as.integer(Sys.getenv("SNOW_PILLOW_AWDB_CHUNK_SIZE", unset = "40")))
if (is.na(AWDB_CHUNK_SIZE) || AWDB_CHUNK_SIZE < 1) AWDB_CHUNK_SIZE <- 40L

## Optional AWDB/SNOTEL preflight.  This avoids spending a long GitHub Action
## retrying every SNOTEL station when AWDB is unreachable from the runner.
AWDB_PREFLIGHT_ENABLED <- !tolower(Sys.getenv(
  "SNOW_PILLOW_AWDB_PREFLIGHT",
  unset = "true"
)) %in% c("false", "f", "0", "no", "n")

AWDB_PREFLIGHT_STATIONS <- suppressWarnings(as.integer(Sys.getenv(
  "SNOW_PILLOW_AWDB_PREFLIGHT_STATIONS",
  unset = "3"
)))
if (is.na(AWDB_PREFLIGHT_STATIONS) || AWDB_PREFLIGHT_STATIONS < 1) AWDB_PREFLIGHT_STATIONS <- 3L

## Daily snow observations that are older than this threshold remain visible but
## are flagged as stale. Missing is never converted to zero.
STALE_DAYS <- suppressWarnings(as.integer(Sys.getenv("SNOW_PILLOW_STALE_DAYS", unset = "7")))
if (is.na(STALE_DAYS) || STALE_DAYS < 1) STALE_DAYS <- 7L

VERY_STALE_DAYS <- suppressWarnings(as.integer(Sys.getenv("SNOW_PILLOW_VERY_STALE_DAYS", unset = "21")))
if (is.na(VERY_STALE_DAYS) || VERY_STALE_DAYS < STALE_DAYS) VERY_STALE_DAYS <- max(21L, STALE_DAYS)

## Implausibly high daily SWE values are treated as invalid in the live/latest
## feed, matching the historical-context QC philosophy.  This prevents one bad
## daily sensor spike from blowing out popup Plot B and hover mini-plot scales.
MAX_VALID_SWE_IN <- suppressWarnings(as.numeric(Sys.getenv("SNOW_PILLOW_MAX_VALID_SWE_IN", unset = "250")))
if (is.na(MAX_VALID_SWE_IN) || MAX_VALID_SWE_IN <= 0) MAX_VALID_SWE_IN <- 250

## CDEC source rule for live/latest display.
## Prefer SNO ADJ / sensor #82 wherever valid.  Use raw SNOW WC / sensor #3
## only after the latest valid #82 date, and only for a short recent tail.  This
## captures brand-new storm data without using #3 to fill old #82 gaps.
CDEC_RAW_SWE_SENSOR <- 3L
CDEC_REVISED_SWE_SENSOR <- 82L
CDEC_DAILY_INTERVAL <- "D"
CDEC_RAW_TAIL_DAYS <- suppressWarnings(as.integer(Sys.getenv(
  "SNOW_PILLOW_CDEC_RAW_TAIL_DAYS",
  unset = "21"
)))
if (is.na(CDEC_RAW_TAIL_DAYS) || CDEC_RAW_TAIL_DAYS < 0) CDEC_RAW_TAIL_DAYS <- 21L

# ==== 4. Small helpers =======================================================

pt_chr <- function(x) {
  x <- as.character(x)
  x <- trimws(x)
  x[x == "" | is.na(x) | toupper(x) %in% c("NA", "NULL", "NAN")] <- NA_character_
  x
}

pt_num <- function(x) {
  suppressWarnings(as.numeric(gsub(",", "", as.character(x))))
}

pt_swe_num <- function(x) {
  ## SWE should not be negative or implausibly high.  Some provider feeds can
  ## emit negative, sentinel, or extreme daily values during melt-out,
  ## maintenance, or sensor/QC edge cases.  Keep those values out of the
  ## browser-facing latest/trace products rather than letting them create
  ## ambiguous statuses or unusable plot scales.
  v <- pt_num(x)
  v[!is.na(v) & v < 0] <- NA_real_
  v[!is.na(v) & v > MAX_VALID_SWE_IN] <- NA_real_
  v
}

pt_negative_swe_count <- function(x) {
  v <- pt_num(x)
  sum(!is.na(v) & v < 0, na.rm = TRUE)
}

pt_high_swe_count <- function(x) {
  v <- pt_num(x)
  sum(!is.na(v) & v > MAX_VALID_SWE_IN, na.rm = TRUE)
}

pt_date <- function(x) {
  if (inherits(x, "Date")) return(x)
  if (inherits(x, "POSIXt")) return(as.Date(x, tz = LOCAL_TZ))

  x_chr <- pt_chr(x)
  out <- suppressWarnings(as.Date(x_chr))

  if (all(is.na(out))) {
    out <- suppressWarnings(as.Date(lubridate::ymd_hms(x_chr, quiet = TRUE, tz = "UTC"), tz = LOCAL_TZ))
  }

  if (all(is.na(out))) {
    out <- suppressWarnings(as.Date(lubridate::ymd(x_chr, quiet = TRUE)))
  }

  out
}

pt_fmt_num <- function(x, digits = 1, suffix = "") {
  x <- suppressWarnings(as.numeric(x))
  out <- rep(NA_character_, length(x))
  ok <- !is.na(x)
  out[ok] <- paste0(formatC(x[ok], format = "f", digits = digits, big.mark = ","), suffix)
  out <- sub("(\\.\\d*?)0+([^0-9]|$)", "\\1\\2", out)
  out <- sub("\\.([^0-9]|$)", "\\1", out)
  out
}

pt_fmt_date_friendly <- function(x) {
  x <- pt_date(x)
  out <- rep(NA_character_, length(x))
  ok <- !is.na(x)
  out[ok] <- format(x[ok], "%b %d, %Y")
  out
}

pt_water_year <- function(date) {
  date <- as.Date(date)
  yr <- as.integer(format(date, "%Y"))
  mo <- as.integer(format(date, "%m"))
  ifelse(mo >= 10L, yr + 1L, yr)
}

pt_water_day <- function(date) {
  date <- as.Date(date)
  wy <- pt_water_year(date)
  wy_start <- as.Date(sprintf("%d-10-01", wy - 1L), format = "%Y-%m-%d")
  as.integer(date - wy_start + 1L)
}

pt_empty_awdb <- function() {
  tibble::tibble(
    provider_station_id = character(),
    nrcs_station_triplet = character(),
    obs_date = as.Date(character()),
    value = numeric(),
    element_code = character()
  )
}

pt_empty_cdec <- function() {
  tibble::tibble(
    provider_station_id = character(),
    obs_date = as.Date(character()),
    value = numeric(),
    sensor_num = integer()
  )
}

first_existing_col <- function(x, choices) {
  hit <- choices[choices %in% names(x)]
  if (length(hit) == 0) NA_character_ else hit[[1]]
}

# ---- 4.1 Robust provider fetch helpers -------------------------------------

PT_FETCH_ATTEMPTS <- suppressWarnings(as.integer(Sys.getenv(
  "SNOW_PILLOW_FETCH_ATTEMPTS",
  unset = "3"
)))
if (is.na(PT_FETCH_ATTEMPTS) || PT_FETCH_ATTEMPTS < 1) PT_FETCH_ATTEMPTS <- 3L

PT_FETCH_TIMEOUT_SEC <- suppressWarnings(as.integer(Sys.getenv(
  "SNOW_PILLOW_FETCH_TIMEOUT_SEC",
  unset = "90"
)))
if (is.na(PT_FETCH_TIMEOUT_SEC) || PT_FETCH_TIMEOUT_SEC < 10) PT_FETCH_TIMEOUT_SEC <- 90L

daily_http <- NULL
if ((identical(Sys.getenv("GITHUB_ACTIONS"), "true") || nzchar(Sys.getenv("BRIM_CDEC_CONTROL_DIR"))) &&
    !identical(Sys.getenv("SNOW_PILLOW_BOUNDED_HTTP"), "true")) {
  stop("Hosted SWE requires the bounded provider transport")
}
if (identical(Sys.getenv("SNOW_PILLOW_BOUNDED_HTTP"), "true")) {
  source("scripts/snow_pillow_daily_http.R", local = TRUE)
  daily_http <- snow_daily_http()
}

pt_fetch_text <- function(url, label, attempts = PT_FETCH_ATTEMPTS, timeout_sec = PT_FETCH_TIMEOUT_SEC,
                          defer_gateway = FALSE) {

  label <- pt_chr(label)
  if (is.na(label)) label <- "provider request"

  gateway_only <- defer_gateway && !is.null(daily_http)
  for (attempt in seq_len(attempts)) {

    resp <- tryCatch({
      if (!is.null(daily_http)) {
        daily_http$get(url, timeout_sec)
      } else {
        handle <- curl::new_handle(
          useragent = "BRIM-snow-pillow-latest/1.0 (+https://github.com/dbo99/brim-live-data-feeds)",
          followlocation = TRUE, timeout = timeout_sec, connecttimeout = min(30L, timeout_sec)
        )
        curl::curl_fetch_memory(url, handle = handle)
      }
    }, error = function(e) e)
    if (!is.null(daily_http)) daily_http$check()
    if (inherits(resp, c("snow_provider_cap", "snow_cdec_interrupted"))) stop(resp)
    if (gateway_only) {
      gateway_only <- !inherits(resp, "error") && isTRUE(resp$verified_gateway)
    }

    if (!inherits(resp, "error")) {
      status <- as.integer(resp$status_code)
      txt <- rawToChar(resp$content)

      if (!is.na(status) && status >= 200L && status < 300L && nzchar(txt)) {
        return(txt)
      }

      msg <- paste0(
        label, " returned HTTP ", status,
        " on attempt ", attempt, "/", attempts,
        if (nzchar(txt)) paste0("; first response chars: ", substr(gsub("\\s+", " ", txt), 1, 160)) else ""
      )
      message(msg)
    } else {
      message(
        label, " failed on attempt ", attempt, "/", attempts,
        "; error: ", conditionMessage(resp)
      )
    }

    if (attempt < attempts) Sys.sleep(pmin(10, attempt * 2))
  }

  if (gateway_only) {
    error <- simpleError(paste(label, "exhausted its attempts on gateway responses"))
    class(error) <- c("snow_awdb_gateway", class(error))
    stop(error)
  }
  message(label, " exhausted ", attempts, " bounded request attempt(s).")
  NULL
}

pt_json_from_url <- function(url, label, attempts = PT_FETCH_ATTEMPTS, defer_gateway = FALSE) {

  txt <- pt_fetch_text(url, label = label, attempts = attempts, defer_gateway = defer_gateway)

  if (is.null(txt) || !nzchar(txt)) {
    return(NULL)
  }

  tryCatch(
    jsonlite::parse_json(txt, simplifyVector = TRUE, flatten = TRUE),
    error = function(e) {
      message(label, " returned text that could not be parsed as JSON; error: ", conditionMessage(e))
      NULL
    }
  )
}

# ==== 5. AWDB / SNOTEL fetch helpers ========================================

parse_awdb_data_response <- function(resp, element_code) {

  empty_out <- pt_empty_awdb()

  if (!is.data.frame(resp) || !"stationTriplet" %in% names(resp) || !"data" %in% names(resp)) {
    return(empty_out)
  }

  pieces <- vector("list", nrow(resp))

  for (i in seq_len(nrow(resp))) {

    trip <- as.character(resp$stationTriplet[i])
    provider_station_id <- stringr::str_extract(trip, "^\\d+")
    data_i <- resp$data[[i]]

    if (!is.data.frame(data_i) || nrow(data_i) == 0 || !"values" %in% names(data_i)) {
      pieces[[i]] <- empty_out
      next
    }

    value_pieces <- vector("list", nrow(data_i))

    for (j in seq_len(nrow(data_i))) {

      vals <- data_i$values[[j]]

      if (!is.data.frame(vals) || nrow(vals) == 0) {
        value_pieces[[j]] <- empty_out
        next
      }

      vals <- tibble::as_tibble(vals)

      date_col <- first_existing_col(vals, c("date", "Date", "datetime", "obsDate"))
      value_col <- first_existing_col(vals, c("value", "Value"))

      if (is.na(date_col) && ncol(vals) >= 1) date_col <- names(vals)[1]
      if (is.na(value_col) && ncol(vals) >= 2) value_col <- names(vals)[2]

      if (is.na(date_col) || is.na(value_col)) {
        value_pieces[[j]] <- empty_out
        next
      }

      value_pieces[[j]] <- tibble::tibble(
        provider_station_id = provider_station_id,
        nrcs_station_triplet = trip,
        obs_date = pt_date(vals[[date_col]]),
        value = pt_num(vals[[value_col]]),
        element_code = element_code
      ) |>
        dplyr::filter(!is.na(obs_date))
    }

    pieces[[i]] <- dplyr::bind_rows(value_pieces)
  }

  dplyr::bind_rows(pieces)
}

build_awdb_data_url <- function(station_triplets, element_code, begin_date, end_date) {

  paste0(
    "https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data?",
    "stationTriplets=", utils::URLencode(paste(station_triplets, collapse = ","), reserved = TRUE),
    "&elements=", utils::URLencode(element_code, reserved = TRUE),
    "&duration=DAILY",
    "&beginDate=", utils::URLencode(as.character(begin_date), reserved = TRUE),
    "&endDate=", utils::URLencode(as.character(end_date), reserved = TRUE),
    "&periodRef=END"
  )
}

run_awdb_preflight <- function(station_triplets,
                               begin_date,
                               end_date,
                               element_code = "WTEQ") {

  station_triplets <- pt_chr(station_triplets)
  station_triplets <- unique(station_triplets[!is.na(station_triplets)])

  out <- list(
    enabled = AWDB_PREFLIGHT_ENABLED,
    passed = NA,
    element_code = element_code,
    station_triplets_tested = character(),
    rows_returned = 0L,
    message = NA_character_
  )

  if (!AWDB_PREFLIGHT_ENABLED) {
    out$passed <- TRUE
    out$message <- "AWDB preflight disabled by SNOW_PILLOW_AWDB_PREFLIGHT."
    return(out)
  }

  if (length(station_triplets) == 0) {
    out$passed <- FALSE
    out$message <- "No SNOTEL station triplets available for AWDB preflight."
    return(out)
  }

  test_trips <- head(station_triplets, AWDB_PREFLIGHT_STATIONS)
  out$station_triplets_tested <- test_trips

  message(
    "AWDB preflight: testing ", length(test_trips), " ", element_code,
    " station(s) before full SNOTEL fetch."
  )

  total_rows <- 0L

  for (trip in test_trips) {

    url <- build_awdb_data_url(
      station_triplets = trip,
      element_code = element_code,
      begin_date = begin_date,
      end_date = end_date
    )

    resp <- pt_json_from_url(
      url,
      label = paste0("AWDB preflight ", element_code, " ", trip)
    )

    rows <- if (!is.null(resp) && is.data.frame(resp) && nrow(resp) > 0) {
      nrow(parse_awdb_data_response(resp, element_code = element_code))
    } else {
      0L
    }

    total_rows <- total_rows + rows

    if (rows > 0) {
      out$passed <- TRUE
      out$rows_returned <- total_rows
      out$message <- paste0(
        "AWDB preflight passed: ", trip, " returned ", rows,
        " parsed ", element_code, " row(s)."
      )
      message(out$message)
      return(out)
    }
  }

  out$passed <- FALSE
  out$rows_returned <- total_rows
  out$message <- paste0(
    "AWDB preflight failed: no parsed ", element_code,
    " rows returned for test triplets: ", paste(test_trips, collapse = ", "),
    ". AWDB may be unreachable from this runner; stopping before full SNOTEL fetch."
  )
  out
}

fetch_awdb_element <- function(station_triplets,
                               element_code,
                               begin_date,
                               end_date,
                               chunk_size = AWDB_CHUNK_SIZE,
                               pause_sec = REQUEST_PAUSE_SEC) {

  station_triplets <- pt_chr(station_triplets)
  station_triplets <- unique(station_triplets[!is.na(station_triplets)])

  empty_out <- pt_empty_awdb()

  if (length(station_triplets) == 0) {
    return(empty_out)
  }

  chunks <- split(
    station_triplets,
    ceiling(seq_along(station_triplets) / chunk_size)
  )

  message("AWDB ", element_code, " chunks: ", length(chunks), " (", length(station_triplets), " stations)")

  fetch_one_awdb_chunk <- function(trips, chunk_label, attempts = PT_FETCH_ATTEMPTS, defer_gateway = FALSE) {

    Sys.sleep(pause_sec)

    awdb_url <- build_awdb_data_url(
      station_triplets = trips,
      element_code = element_code,
      begin_date = begin_date,
      end_date = end_date
    )

    resp <- pt_json_from_url(
      awdb_url,
      label = paste0("AWDB ", element_code, " ", chunk_label, " (", length(trips), " station(s))"),
      attempts = attempts, defer_gateway = defer_gateway
    )

    if (is.null(resp) || !is.data.frame(resp) || nrow(resp) == 0) {
      return(empty_out)
    }

    parse_awdb_data_response(resp, element_code = element_code)
  }

  deferred <- list()
  out <- purrr::imap(chunks, function(trips, idx) {

    chunk_rows <- tryCatch(
      fetch_one_awdb_chunk(trips, paste0("chunk ", idx, "/", length(chunks)),
                           defer_gateway = length(trips) > 1L),
      snow_awdb_gateway = function(e) NULL
    )
    if (is.null(chunk_rows)) {
      # Gateway responses say nothing about individual stations. Finish
      # the other roster chunks first, then use one fallback GET for this group.
      message("AWDB ", element_code, " deferring gateway-failed chunk ", idx)
      deferred[[as.character(idx)]] <<- trips
      return(empty_out)
    }

    ## If a multi-station chunk fails or parses empty, retry station-by-station.
    ## This is slower but much safer for GitHub Actions and avoids publishing a
    ## zero-SNOTEL feed because one large chunk request failed.
    if (nrow(chunk_rows) == 0 && length(trips) > 1) {
      message(
        "AWDB ", element_code, " chunk ", idx, " returned 0 rows; ",
        "retrying ", length(trips), " station(s) individually."
      )

      indiv <- purrr::map(trips, function(trip) {
        fetch_one_awdb_chunk(trip, paste0("station ", trip))
      })

      return(dplyr::bind_rows(indiv))
    }

    chunk_rows
  })

  for (idx in names(deferred)) {
    recovered <- fetch_one_awdb_chunk(deferred[[idx]], paste("deferred chunk", idx), attempts = 1L)
    if (!nrow(recovered)) {
      stop("AWDB ", element_code, " deferred chunk ", idx,
           " remains unavailable", call. = FALSE)
    }
    out[[idx]] <- recovered
  }

  dplyr::bind_rows(out)
}


# ==== 6. CDEC fetch helper ===================================================

pt_parse_cdec_json_response <- function(resp, id, sensor_num) {

  empty_out <- pt_empty_cdec()

  if (is.null(resp) || !is.data.frame(resp) || nrow(resp) == 0) {
    return(empty_out)
  }

  raw <- tibble::as_tibble(resp)
  names(raw) <- make.names(tolower(names(raw)))

  station_col <- first_existing_col(raw, c("stationid", "station.id", "station_id", "id", "station"))
  date_col    <- first_existing_col(raw, c("date", "datetime", "obsdate", "obs.date", "eventdate", "event.date"))
  value_col   <- first_existing_col(raw, c("value", "sensorvalue", "sensor.value", "obsvalue", "obs.value"))

  if (is.na(date_col) || is.na(value_col)) {
    message(
      "CDEC direct JSON for ", id,
      " could not be standardized. Columns: ", paste(names(raw), collapse = ", ")
    )
    return(empty_out)
  }

  provider_station_id <- if (!is.na(station_col)) {
    pt_chr(raw[[station_col]])
  } else {
    rep(id, nrow(raw))
  }

  tibble::tibble(
    provider_station_id = provider_station_id,
    obs_date = pt_date(raw[[date_col]]),
    value = pt_num(raw[[value_col]]),
    sensor_num = as.integer(sensor_num)
  ) |>
    dplyr::filter(!is.na(.data$provider_station_id), !is.na(.data$obs_date))
}

fetch_cdec_swe <- function(cdec_ids,
                           sensor_num,
                           sensor_label,
                           begin_date,
                           end_date,
                           pause_sec = REQUEST_PAUSE_SEC) {

  cdec_ids <- pt_chr(cdec_ids)
  cdec_ids <- unique(cdec_ids[!is.na(cdec_ids)])
  sensor_num <- as.integer(sensor_num)
  sensor_label <- pt_chr(sensor_label)
  if (is.na(sensor_label)) sensor_label <- paste0("sensor ", sensor_num)

  empty_out <- pt_empty_cdec()

  if (length(cdec_ids) == 0) {
    return(empty_out)
  }

  message("CDEC SWE stations to query: ", length(cdec_ids), " (", sensor_label, " / sensor ", sensor_num, ")")

  pieces <- purrr::map(cdec_ids, function(id) {

    Sys.sleep(pause_sec)

    cdec_url <- paste0(
      "https://cdec.water.ca.gov/dynamicapp/req/JSONDataServlet?",
      "Stations=", utils::URLencode(id, reserved = TRUE),
      "&SensorNums=", sensor_num,
      "&dur_code=", CDEC_DAILY_INTERVAL,
      "&Start=", utils::URLencode(as.character(begin_date), reserved = TRUE),
      "&End=", utils::URLencode(as.character(end_date), reserved = TRUE)
    )

    resp <- pt_json_from_url(cdec_url, label = paste0("CDEC direct JSON ", id, " sensor ", sensor_num))
    direct_rows <- pt_parse_cdec_json_response(resp, id = id, sensor_num = sensor_num)

    if (is.data.frame(direct_rows) && nrow(direct_rows) > 0) {
      return(direct_rows)
    }

    if (!is.null(daily_http)) {
      # The library fallback reads the same servlet through an unmetered HTTP URL.
      # Retain its single second look through the bounded HTTPS reader.
      retry <- pt_json_from_url(cdec_url, label = paste("CDEC fallback", id, sensor_num), attempts = 1L)
      return(pt_parse_cdec_json_response(retry, id, sensor_num))
    }

    message("CDEC direct JSON returned no rows for ", id, " sensor ", sensor_num, "; trying sharpshootR fallback once.")

    raw <- withCallingHandlers(
      tryCatch(
        sharpshootR::CDECquery(
          id = id,
          sensor = sensor_num,
          interval = CDEC_DAILY_INTERVAL,
          start = as.character(begin_date),
          end = as.character(end_date)
        ),
        error = function(e) {
          message("CDEC sharpshootR fallback failed for ", id, " sensor ", sensor_num, "; error: ", conditionMessage(e))
          NULL
        }
      ),
      warning = function(w) {
        message("CDEC sharpshootR fallback warning for ", id, " sensor ", sensor_num, "; warning: ", conditionMessage(w))
        invokeRestart("muffleWarning")
      }
    )

    if (is.null(raw) || !is.data.frame(raw) || nrow(raw) == 0) {
      return(empty_out)
    }

    raw <- tibble::as_tibble(raw)

    station_col <- first_existing_col(raw, c("station_id", "id", "station", "Station", "STATION_ID"))
    date_col    <- first_existing_col(raw, c("datetime", "date", "obs_date", "Date", "DATE"))
    value_col   <- first_existing_col(raw, c("value", "VALUE", "snow_water_content", "SWE"))

    if (is.na(date_col) || is.na(value_col)) {
      return(empty_out)
    }

    provider_station_id <- if (!is.na(station_col)) {
      pt_chr(raw[[station_col]])
    } else {
      rep(id, nrow(raw))
    }

    tibble::tibble(
      provider_station_id = provider_station_id,
      obs_date = pt_date(raw[[date_col]]),
      value = pt_num(raw[[value_col]]),
      sensor_num = sensor_num
    ) |>
      dplyr::filter(!is.na(.data$provider_station_id), !is.na(.data$obs_date))
  })

  dplyr::bind_rows(pieces)
}

select_cdec_swe_source <- function(cdec_sensor3_obs,
                                   cdec_sensor82_obs,
                                   raw_tail_days = CDEC_RAW_TAIL_DAYS) {

  empty <- cdec_sensor3_obs |>
    dplyr::slice(0)

  if ((!is.data.frame(cdec_sensor3_obs) || nrow(cdec_sensor3_obs) == 0) &&
      (!is.data.frame(cdec_sensor82_obs) || nrow(cdec_sensor82_obs) == 0)) {
    return(empty)
  }

  sensor82_valid <- cdec_sensor82_obs |>
    dplyr::filter(!is.na(.data$swe_in)) |>
    dplyr::mutate(
      source_element = "CDEC_SENSOR_82_SNO_ADJ",
      swe_source_class = "cdec_sno_adj_82",
      swe_source_label = "CDEC SNO ADJ (#82)",
      swe_source_note = "CDEC revised/adjusted SWE source."
    )

  sensor3_valid <- cdec_sensor3_obs |>
    dplyr::filter(!is.na(.data$swe_in)) |>
    dplyr::mutate(
      source_element = "CDEC_SENSOR_3_SNOW_WC",
      swe_source_class = "cdec_snow_wc_3",
      swe_source_label = "CDEC SNOW WC (#3)",
      swe_source_note = "CDEC raw snow-water-content source."
    )

  latest82 <- sensor82_valid |>
    dplyr::group_by(.data$station_uid) |>
    dplyr::summarise(
      latest_82_date = max(.data$obs_date, na.rm = TRUE),
      .groups = "drop"
    )

  ## Use #3 only as a short recent tail after the latest valid #82 value.  Do not
  ## use #3 to fill older holes in #82.  If a station has no valid #82 at all in
  ## the fetch window, keep #3 as an explicit fallback so active stations are not
  ## silently dropped.
  raw_tail <- sensor3_valid |>
    dplyr::left_join(latest82, by = "station_uid") |>
    dplyr::filter(
      (is.na(.data$latest_82_date)) |
        (.data$obs_date > .data$latest_82_date &
           .data$obs_date <= .data$latest_82_date + raw_tail_days)
    ) |>
    dplyr::mutate(
      source_element = dplyr::if_else(
        is.na(.data$latest_82_date),
        "CDEC_SENSOR_3_FALLBACK_NO_82",
        "CDEC_SENSOR_3_RECENT_RAW_TAIL"
      ),
      swe_source_class = dplyr::if_else(
        is.na(.data$latest_82_date),
        "cdec_snow_wc_3_fallback_no_82",
        "cdec_snow_wc_3_recent_tail"
      ),
      swe_source_label = dplyr::if_else(
        is.na(.data$latest_82_date),
        "CDEC SNOW WC (#3 fallback; no #82)",
        paste0("CDEC SNOW WC (#3 limited raw tail <=", raw_tail_days, "d)")
      ),
      swe_source_note = dplyr::if_else(
        is.na(.data$latest_82_date),
        "No valid #82 adjusted SWE found in fetch window; using raw #3 fallback.",
        paste0("Limited raw #3 tail after latest valid #82, capped at ", raw_tail_days, " days.")
      )
    ) |>
    dplyr::select(-"latest_82_date")

  dplyr::bind_rows(sensor82_valid, raw_tail) |>
    dplyr::arrange(.data$station_uid, .data$obs_date, .data$source_element) |>
    dplyr::distinct(.data$station_uid, .data$obs_date, .keep_all = TRUE)
}

# ==== 7. Observation summarizers ============================================

latest_and_delta <- function(obs,
                             id_col = "station_uid",
                             value_col = "swe_in",
                             date_col = "obs_date") {

  empty_out <- tibble::tibble(
    station_uid = character(),
    latest_swe_in = numeric(),
    latest_swe_date_local = character(),
    latest_swe_age_days = integer(),
    swe_delta_1day_in = numeric(),
    swe_delta_2day_in = numeric(),
    swe_delta_3day_in = numeric(),
    swe_delta_7day_in = numeric(),
    n_current_wy_swe_obs = integer(),
    n_current_wy_swe_zero_obs = integer(),
    n_current_wy_swe_positive_obs = integer(),
    latest_swe_source_element = character(),
    latest_swe_source_class = character(),
    latest_swe_source_label = character(),
    latest_swe_source_note = character(),
    swe_delta_1day_source_class = character(),
    swe_delta_2day_source_class = character(),
    swe_delta_3day_source_class = character(),
    swe_delta_7day_source_class = character(),
    swe_delta_suppressed_stale_latest = logical(),
    swe_delta_suppressed_reason = character()
  )

  if (!is.data.frame(obs) || nrow(obs) == 0) {
    return(empty_out)
  }

  source_element_col <- if ("source_element" %in% names(obs)) "source_element" else NA_character_
  source_class_col <- if ("swe_source_class" %in% names(obs)) "swe_source_class" else NA_character_
  source_label_col <- if ("swe_source_label" %in% names(obs)) "swe_source_label" else NA_character_
  source_note_col <- if ("swe_source_note" %in% names(obs)) "swe_source_note" else NA_character_

  obs2 <- obs |>
    dplyr::mutate(
      .pt_source_element = if (!is.na(source_element_col)) as.character(.data[[source_element_col]]) else NA_character_,
      .pt_source_class = if (!is.na(source_class_col)) as.character(.data[[source_class_col]]) else NA_character_,
      .pt_source_label = if (!is.na(source_label_col)) as.character(.data[[source_label_col]]) else NA_character_,
      .pt_source_note = if (!is.na(source_note_col)) as.character(.data[[source_note_col]]) else NA_character_
    ) |>
    dplyr::transmute(
      station_uid = as.character(.data[[id_col]]),
      obs_date = as.Date(.data[[date_col]]),
      swe_in = pt_num(.data[[value_col]]),
      source_element = .data$.pt_source_element,
      swe_source_class = .data$.pt_source_class,
      swe_source_label = .data$.pt_source_label,
      swe_source_note = .data$.pt_source_note
    ) |>
    dplyr::filter(!is.na(.data$station_uid), !is.na(.data$obs_date), !is.na(.data$swe_in))

  if (nrow(obs2) == 0) {
    return(empty_out)
  }

  stats <- obs2 |>
    dplyr::group_by(.data$station_uid) |>
    dplyr::summarise(
      n_current_wy_swe_obs = dplyr::n(),
      n_current_wy_swe_zero_obs = sum(.data$swe_in == 0, na.rm = TRUE),
      n_current_wy_swe_positive_obs = sum(.data$swe_in > 0, na.rm = TRUE),
      .groups = "drop"
    )

  latest <- obs2 |>
    dplyr::arrange(.data$station_uid, dplyr::desc(.data$obs_date)) |>
    dplyr::group_by(.data$station_uid) |>
    dplyr::slice(1) |>
    dplyr::ungroup() |>
    dplyr::rename(
      latest_swe_date = obs_date,
      latest_swe_in = swe_in,
      latest_swe_source_element = source_element,
      latest_swe_source_class = swe_source_class,
      latest_swe_source_label = swe_source_label,
      latest_swe_source_note = swe_source_note
    )

  delta_ref <- function(days_back) {
    latest |>
      dplyr::select("station_uid", "latest_swe_date", "latest_swe_in", "latest_swe_source_class") |>
      dplyr::left_join(obs2, by = "station_uid", relationship = "many-to-many") |>
      dplyr::filter(.data$obs_date <= .data$latest_swe_date - days_back) |>
      dplyr::arrange(.data$station_uid, dplyr::desc(.data$obs_date)) |>
      dplyr::group_by(.data$station_uid) |>
      dplyr::slice(1) |>
      dplyr::ungroup() |>
      dplyr::transmute(
        station_uid = .data$station_uid,
        ref_value = .data$swe_in,
        delta = .data$latest_swe_in - .data$swe_in,
        delta_source_class = dplyr::case_when(
          is.na(.data$latest_swe_source_class) & is.na(.data$swe_source_class) ~ NA_character_,
          is.na(.data$latest_swe_source_class) | is.na(.data$swe_source_class) ~ "mixed_or_unknown",
          .data$latest_swe_source_class == .data$swe_source_class ~ .data$latest_swe_source_class,
          TRUE ~ paste0(.data$swe_source_class, " -> ", .data$latest_swe_source_class)
        )
      )
  }

  d1 <- delta_ref(1L) |>
    dplyr::transmute(station_uid = .data$station_uid, swe_delta_1day_in = .data$delta, swe_delta_1day_source_class = .data$delta_source_class)

  d2 <- delta_ref(2L) |>
    dplyr::transmute(station_uid = .data$station_uid, swe_delta_2day_in = .data$delta, swe_delta_2day_source_class = .data$delta_source_class)

  d3 <- delta_ref(3L) |>
    dplyr::transmute(station_uid = .data$station_uid, swe_delta_3day_in = .data$delta, swe_delta_3day_source_class = .data$delta_source_class)

  d7 <- delta_ref(7L) |>
    dplyr::transmute(station_uid = .data$station_uid, swe_delta_7day_in = .data$delta, swe_delta_7day_source_class = .data$delta_source_class)

  latest |>
    dplyr::left_join(d1, by = "station_uid") |>
    dplyr::left_join(d2, by = "station_uid") |>
    dplyr::left_join(d3, by = "station_uid") |>
    dplyr::left_join(d7, by = "station_uid") |>
    dplyr::left_join(stats, by = "station_uid") |>
    dplyr::mutate(
      latest_swe_age_days = as.integer(TODAY_LOCAL - .data$latest_swe_date),
      latest_swe_date_local = as.character(.data$latest_swe_date),
      swe_delta_suppressed_stale_latest = !is.na(.data$latest_swe_age_days) & .data$latest_swe_age_days > STALE_DAYS,
      swe_delta_suppressed_reason = dplyr::case_when(
        .data$swe_delta_suppressed_stale_latest ~ paste0(
          "Latest SWE observation is older than ", STALE_DAYS,
          " days; recent-change deltas suppressed."
        ),
        TRUE ~ NA_character_
      ),
      swe_delta_1day_in = dplyr::if_else(.data$swe_delta_suppressed_stale_latest, NA_real_, .data$swe_delta_1day_in),
      swe_delta_2day_in = dplyr::if_else(.data$swe_delta_suppressed_stale_latest, NA_real_, .data$swe_delta_2day_in),
      swe_delta_3day_in = dplyr::if_else(.data$swe_delta_suppressed_stale_latest, NA_real_, .data$swe_delta_3day_in),
      swe_delta_7day_in = dplyr::if_else(.data$swe_delta_suppressed_stale_latest, NA_real_, .data$swe_delta_7day_in),
      swe_delta_1day_source_class = dplyr::if_else(.data$swe_delta_suppressed_stale_latest, "suppressed_stale_latest", .data$swe_delta_1day_source_class),
      swe_delta_2day_source_class = dplyr::if_else(.data$swe_delta_suppressed_stale_latest, "suppressed_stale_latest", .data$swe_delta_2day_source_class),
      swe_delta_3day_source_class = dplyr::if_else(.data$swe_delta_suppressed_stale_latest, "suppressed_stale_latest", .data$swe_delta_3day_source_class),
      swe_delta_7day_source_class = dplyr::if_else(.data$swe_delta_suppressed_stale_latest, "suppressed_stale_latest", .data$swe_delta_7day_source_class)
    ) |>
    dplyr::select(
      "station_uid",
      "latest_swe_in",
      "latest_swe_date_local",
      "latest_swe_age_days",
      "swe_delta_1day_in",
      "swe_delta_2day_in",
      "swe_delta_3day_in",
      "swe_delta_7day_in",
      "n_current_wy_swe_obs",
      "n_current_wy_swe_zero_obs",
      "n_current_wy_swe_positive_obs",
      "latest_swe_source_element",
      "latest_swe_source_class",
      "latest_swe_source_label",
      "latest_swe_source_note",
      "swe_delta_1day_source_class",
      "swe_delta_2day_source_class",
      "swe_delta_3day_source_class",
      "swe_delta_7day_source_class",
      "swe_delta_suppressed_stale_latest",
      "swe_delta_suppressed_reason"
    )
}

latest_depth <- function(obs) {

  if (!is.data.frame(obs) || nrow(obs) == 0) {
    return(tibble::tibble(
      station_uid = character(),
      latest_snow_depth_in = numeric(),
      latest_snow_depth_date_local = character()
    ))
  }

  obs |>
    dplyr::transmute(
      station_uid = as.character(.data$station_uid),
      obs_date = as.Date(.data$obs_date),
      snow_depth_in = pt_num(.data$snow_depth_in)
    ) |>
    dplyr::filter(!is.na(.data$station_uid), !is.na(.data$obs_date), !is.na(.data$snow_depth_in)) |>
    dplyr::arrange(.data$station_uid, dplyr::desc(.data$obs_date)) |>
    dplyr::group_by(.data$station_uid) |>
    dplyr::slice(1) |>
    dplyr::ungroup() |>
    dplyr::transmute(
      station_uid = .data$station_uid,
      latest_snow_depth_in = .data$snow_depth_in,
      latest_snow_depth_date_local = as.character(.data$obs_date)
    )
}

# ==== 8. GeoJSON writer ======================================================

write_point_geojson <- function(x, path) {

  x <- x |>
    dplyr::filter(!is.na(.data$latitude), !is.na(.data$longitude))

  props <- x |>
    dplyr::mutate(
      dplyr::across(where(is.Date), as.character),
      dplyr::across(where(is.POSIXt), as.character)
    )

  features <- purrr::pmap(
    props,
    function(...) {
      row <- list(...)
      lat <- suppressWarnings(as.numeric(row$latitude))
      lon <- suppressWarnings(as.numeric(row$longitude))

      row$latitude <- lat
      row$longitude <- lon

      list(
        type = "Feature",
        geometry = list(
          type = "Point",
          coordinates = c(lon, lat)
        ),
        properties = row
      )
    }
  )

  fc <- list(
    type = "FeatureCollection",
    features = features
  )

  jsonlite::write_json(
    fc,
    path = path,
    auto_unbox = TRUE,
    na = "null",
    null = "null",
    pretty = FALSE,
    digits = 8
  )

  invisible(path)
}

# ==== 9. Read station index ==================================================

if (!file.exists(STATION_INDEX_CSV)) {
  stop(
    "Missing snow-pillow station index: ", STATION_INDEX_CSV,
    "\nRun export_snow_pillow_live_inputs() from the BRIM root first."
  )
}

message("Reading snow-pillow station index: ", STATION_INDEX_CSV)

stations <- readr::read_csv(STATION_INDEX_CSV, show_col_types = FALSE) |>
  dplyr::mutate(
    station_uid = pt_chr(.data$station_uid),
    live_provider_key = pt_chr(.data$live_provider_key),
    provider_station_id = pt_chr(.data$provider_station_id),
    nrcs_station_triplet = pt_chr(.data$nrcs_station_triplet),
    cdec_id = pt_chr(.data$cdec_id),
    latitude = pt_num(.data$latitude),
    longitude = pt_num(.data$longitude),
    elevation_ft = pt_num(.data$elevation_ft)
  ) |>
  dplyr::filter(!is.na(.data$station_uid), !is.na(.data$provider_station_id))

if (!is.na(STATION_LIMIT) && STATION_LIMIT > 0) {
  message("Development station limit active: ", STATION_LIMIT)
  stations <- stations |>
    dplyr::slice_head(n = STATION_LIMIT)
}

message("Stations in latest-feed build: ", nrow(stations))
message("Fetch window: ", as.character(FETCH_START_DATE), " to ", as.character(FETCH_END_DATE), " (WY", CURRENT_WY, ")")

# ==== 10. Fetch current-water-year observations =============================

snotel_stations <- stations |>
  dplyr::filter(.data$live_provider_key == "nrcs_snotel")

cdec_stations <- stations |>
  dplyr::filter(.data$live_provider_key == "cdec_snow_sensor")

message("NRCS/SNOTEL rows in station index: ", nrow(snotel_stations))
message("CDEC rows in station index: ", nrow(cdec_stations))

# Fetch through FETCH_END_DATE, but require completeness only for completed
# Pacific days. Retain the one-day guard when the water year has just begun.
expected_fetch_days <- max(1L, as.integer(FETCH_END_DATE - FETCH_START_DATE + 1L))
completed_fetch_end_date <- min(FETCH_END_DATE, TODAY_LOCAL - 1L)
coverage_days <- max(1L, as.integer(completed_fetch_end_date - FETCH_START_DATE + 1L))
snotel_requested_station_days <- nrow(snotel_stations) * expected_fetch_days
cdec_requested_station_days <- nrow(cdec_stations) * expected_fetch_days
in_low_snow_reporting_season <- as.integer(format(TODAY_LOCAL, "%m")) %in% c(7L, 8L, 9L)

provider_completeness_defaults <- snow_provider_completeness_defaults()
qa_min_snotel_station_fraction <- snow_env_fraction(
  "SNOW_PILLOW_QA_MIN_SNOTEL_STATION_FRACTION",
  provider_completeness_defaults$nrcs_snotel$station_fraction
)
qa_min_snotel_row_fraction <- snow_env_fraction(
  "SNOW_PILLOW_QA_MIN_SNOTEL_ROW_FRACTION",
  provider_completeness_defaults$nrcs_snotel$row_fraction
)
qa_min_cdec_station_fraction <- snow_env_fraction(
  "SNOW_PILLOW_QA_MIN_CDEC_STATION_FRACTION",
  provider_completeness_defaults$cdec_snow_sensor$station_fraction
)
qa_min_cdec_row_fraction <- snow_env_fraction(
  "SNOW_PILLOW_QA_MIN_CDEC_ROW_FRACTION",
  provider_completeness_defaults$cdec_snow_sensor$row_fraction
)

snotel_completeness <- snow_provider_completeness_minimums(
  provider_id = "nrcs_snotel",
  indexed_station_count = nrow(snotel_stations),
  expected_fetch_days = coverage_days,
  station_fraction = qa_min_snotel_station_fraction,
  row_fraction = qa_min_snotel_row_fraction
)
cdec_completeness <- snow_provider_completeness_minimums(
  provider_id = "cdec_snow_sensor",
  indexed_station_count = nrow(cdec_stations),
  expected_fetch_days = coverage_days,
  station_fraction = qa_min_cdec_station_fraction,
  row_fraction = qa_min_cdec_row_fraction
)

qa_min_snotel_wteq_rows <- snow_env_integer(
  "SNOW_PILLOW_QA_MIN_SNOTEL_WTEQ_ROWS",
  default = snotel_completeness$min_rows,
  minimum_allowed = snotel_completeness$min_rows,
  maximum_allowed = snotel_requested_station_days
)
qa_min_snotel_snwd_rows <- snow_env_integer(
  "SNOW_PILLOW_QA_MIN_SNOTEL_SNWD_ROWS",
  default = snotel_completeness$min_rows,
  minimum_allowed = snotel_completeness$min_rows,
  maximum_allowed = snotel_requested_station_days
)
qa_min_cdec_swe_rows <- snow_env_integer(
  "SNOW_PILLOW_QA_MIN_CDEC_SWE_ROWS",
  default = cdec_completeness$min_rows,
  minimum_allowed = cdec_completeness$min_rows,
  maximum_allowed = cdec_requested_station_days
)
qa_min_snotel_sites <- snow_env_integer(
  "SNOW_PILLOW_QA_MIN_SNOTEL_SITES",
  default = snotel_completeness$min_sites,
  minimum_allowed = snotel_completeness$min_sites,
  maximum_allowed = nrow(snotel_stations)
)
qa_min_cdec_sites <- snow_env_integer(
  "SNOW_PILLOW_QA_MIN_CDEC_SITES",
  default = cdec_completeness$min_sites,
  minimum_allowed = cdec_completeness$min_sites,
  maximum_allowed = nrow(cdec_stations)
)

qa_min_trace_rows_default <- qa_min_snotel_wteq_rows + qa_min_cdec_swe_rows
qa_min_trace_rows <- snow_env_integer(
  "SNOW_PILLOW_QA_MIN_CURRENT_WY_TRACE_ROWS",
  default = qa_min_trace_rows_default,
  minimum_allowed = qa_min_trace_rows_default,
  maximum_allowed = nrow(stations) * expected_fetch_days
)
qa_min_latest_swe_rows_default <- if (in_low_snow_reporting_season) {
  min(10L, nrow(stations))
} else {
  min(nrow(stations), max(200L, ceiling(nrow(stations) * 0.75)))
}
qa_min_latest_swe_rows <- snow_env_integer(
  "SNOW_PILLOW_QA_MIN_LATEST_SWE_ROWS",
  default = qa_min_latest_swe_rows_default,
  minimum_allowed = qa_min_latest_swe_rows_default,
  maximum_allowed = nrow(stations)
)

empty_awdb_preflight <- list(
  enabled = AWDB_PREFLIGHT_ENABLED,
  passed = FALSE,
  element_code = "WTEQ",
  station_triplets_tested = character(),
  rows_returned = 0L,
  message = "AWDB preflight did not complete."
)

message("Provider attempt: nrcs_snotel (AWDB WTEQ and SNWD).")
awdb_fetch_started_at_utc <- snow_utc_now()
awdb_attempt <- tryCatch(
  {
    preflight <- run_awdb_preflight(
      station_triplets = snotel_stations$nrcs_station_triplet,
      begin_date = FETCH_START_DATE,
      end_date = FETCH_END_DATE,
      element_code = "WTEQ"
    )
    if (!isTRUE(preflight$passed)) {
      stop(preflight$message, call. = FALSE)
    }

    list(
      completed = TRUE,
      preflight = preflight,
      wteq = fetch_awdb_element(
        station_triplets = snotel_stations$nrcs_station_triplet,
        element_code = "WTEQ",
        begin_date = FETCH_START_DATE,
        end_date = FETCH_END_DATE
      ),
      snwd = fetch_awdb_element(
        station_triplets = snotel_stations$nrcs_station_triplet,
        element_code = "SNWD",
        begin_date = FETCH_START_DATE,
        end_date = FETCH_END_DATE
      ),
      failure_reason = NA_character_
    )
  },
  error = function(e) {
    list(
      completed = FALSE,
      preflight = if (exists("preflight", inherits = FALSE)) preflight else empty_awdb_preflight,
      wteq = pt_empty_awdb(),
      snwd = pt_empty_awdb(),
      failure_reason = snow_safe_failure_reason(conditionMessage(e))
    )
  }
)
if (!is.null(daily_http)) daily_http$check()
awdb_fetch_completed_at_utc <- snow_utc_now()

message("Provider attempt: cdec_snow_sensor (CDEC sensors #3 and #82).")
cdec_fetch_started_at_utc <- snow_utc_now()
cdec_attempt <- tryCatch(
  {
    if (identical(Sys.getenv("SWE_CDEC_ACTIVITY"), "skip") && !is.null(daily_http)) {
      stop("CDEC acquisition excluded by authenticated provider hold", call. = FALSE)
    }
    list(
      completed = TRUE,
      sensor3 = fetch_cdec_swe(
        cdec_ids = cdec_stations$cdec_id,
        sensor_num = CDEC_RAW_SWE_SENSOR,
        sensor_label = "SNOW WC / raw SWE",
        begin_date = FETCH_START_DATE,
        end_date = FETCH_END_DATE
      ),
      sensor82 = fetch_cdec_swe(
        cdec_ids = cdec_stations$cdec_id,
        sensor_num = CDEC_REVISED_SWE_SENSOR,
        sensor_label = "SNO ADJ / revised SWE",
        begin_date = FETCH_START_DATE,
        end_date = FETCH_END_DATE
      ),
      failure_reason = NA_character_
    )
  },
  error = function(e) {
    list(
      completed = FALSE,
      sensor3 = pt_empty_cdec(),
      sensor82 = pt_empty_cdec(),
      failure_reason = snow_safe_failure_reason(conditionMessage(e))
    )
  }
)
if (!is.null(daily_http)) daily_http$check()
if (!is.null(daily_http)) {
  daily_http$finish_cdec()
  if (daily_http$interrupted()) {
    cdec_attempt$completed <- FALSE
    cdec_attempt$failure_reason <- "CDEC response directive is unknown"
  }
}
cdec_fetch_completed_at_utc <- snow_utc_now()

awdb_preflight <- awdb_attempt$preflight
snotel_wteq <- awdb_attempt$wteq
snotel_snwd <- awdb_attempt$snwd
cdec_swe_3 <- cdec_attempt$sensor3
cdec_swe_82 <- cdec_attempt$sensor82

message(
  "Rows returned: SNOTEL WTEQ = ", nrow(snotel_wteq),
  "; SNOTEL SNWD = ", nrow(snotel_snwd),
  "; CDEC #3 SWE = ", nrow(cdec_swe_3),
  "; CDEC #82 SWE = ", nrow(cdec_swe_82)
)

# ==== 11. Standardize observations ==========================================

snotel_key <- snotel_stations |>
  dplyr::select(
    "station_uid",
    "nrcs_station_triplet",
    "provider_station_id",
    "provider",
    "station_name"
  ) |>
  dplyr::rename(
    station_provider_station_id = provider_station_id,
    station_provider = provider,
    station_name_index = station_name
  )

cdec_key <- cdec_stations |>
  dplyr::select(
    "station_uid",
    "cdec_id",
    "provider_station_id",
    "provider",
    "station_name"
  ) |>
  dplyr::rename(
    station_provider_station_id = provider_station_id,
    station_provider = provider,
    station_name_index = station_name
  )

snotel_swe_obs <- snotel_wteq |>
  dplyr::left_join(snotel_key, by = "nrcs_station_triplet") |>
  dplyr::transmute(
    station_uid = .data$station_uid,
    provider = .data$station_provider,
    provider_station_id = dplyr::coalesce(.data$station_provider_station_id, .data$provider_station_id),
    station_name = .data$station_name_index,
    obs_date = as.Date(.data$obs_date),
    raw_swe_in = pt_num(.data$value),
    swe_in = pt_swe_num(.data$value),
    source_element = "WTEQ",
    swe_source_class = "nrcs_wteq",
    swe_source_label = "NRCS WTEQ",
    swe_source_note = "NRCS/SNOTEL daily SWE source."
  ) |>
  dplyr::filter(!is.na(.data$station_uid), !is.na(.data$obs_date)) |>
  dplyr::arrange(.data$station_uid, .data$obs_date) |>
  dplyr::distinct(.data$station_uid, .data$obs_date, .keep_all = TRUE)

snotel_depth_obs <- snotel_snwd |>
  dplyr::left_join(snotel_key, by = "nrcs_station_triplet") |>
  dplyr::transmute(
    station_uid = .data$station_uid,
    obs_date = as.Date(.data$obs_date),
    snow_depth_in = pt_num(.data$value)
  ) |>
  dplyr::filter(
    !is.na(.data$station_uid),
    !is.na(.data$obs_date),
    !is.na(.data$snow_depth_in),
    is.finite(.data$snow_depth_in),
    .data$snow_depth_in >= 0
  ) |>
  dplyr::arrange(.data$station_uid, .data$obs_date) |>
  dplyr::distinct(.data$station_uid, .data$obs_date, .keep_all = TRUE)

standardize_cdec_obs <- function(x, source_element, source_class, source_label, source_note) {
  x |>
    dplyr::left_join(cdec_key, by = c("provider_station_id" = "cdec_id")) |>
    dplyr::transmute(
      station_uid = .data$station_uid,
      provider = .data$station_provider,
      provider_station_id = dplyr::coalesce(.data$station_provider_station_id, .data$provider_station_id),
      station_name = .data$station_name_index,
      obs_date = as.Date(.data$obs_date),
      raw_swe_in = pt_num(.data$value),
      swe_in = pt_swe_num(.data$value),
      source_element = source_element,
      swe_source_class = source_class,
      swe_source_label = source_label,
      swe_source_note = source_note
    ) |>
    dplyr::filter(!is.na(.data$station_uid), !is.na(.data$obs_date))
}

cdec_swe_3_obs <- standardize_cdec_obs(
  cdec_swe_3,
  source_element = "CDEC_SENSOR_3_SNOW_WC",
  source_class = "cdec_snow_wc_3",
  source_label = "CDEC SNOW WC (#3)",
  source_note = "CDEC raw snow-water-content source."
)

cdec_swe_82_obs <- standardize_cdec_obs(
  cdec_swe_82,
  source_element = "CDEC_SENSOR_82_SNO_ADJ",
  source_class = "cdec_sno_adj_82",
  source_label = "CDEC SNO ADJ (#82)",
  source_note = "CDEC revised/adjusted SWE source."
)

cdec_swe_obs <- select_cdec_swe_source(
  cdec_sensor3_obs = cdec_swe_3_obs,
  cdec_sensor82_obs = cdec_swe_82_obs,
  raw_tail_days = CDEC_RAW_TAIL_DAYS
)

cdec_selected_source_counts <- cdec_swe_obs |>
  dplyr::arrange(.data$station_uid, dplyr::desc(.data$obs_date)) |>
  dplyr::group_by(.data$station_uid) |>
  dplyr::slice(1) |>
  dplyr::ungroup() |>
  dplyr::count(.data$swe_source_class, .data$swe_source_label, name = "stations") |>
  dplyr::arrange(.data$swe_source_class, .data$swe_source_label)

cdec_trace_source_counts <- cdec_swe_obs |>
  dplyr::count(.data$swe_source_class, .data$swe_source_label, name = "rows") |>
  dplyr::arrange(.data$swe_source_class, .data$swe_source_label)

message("CDEC selected current-WY rows after #82-preferred source selection: ", nrow(cdec_swe_obs))
message("CDEC latest-source station counts:")
print(cdec_selected_source_counts, n = Inf)

invalid_negative_snotel_swe_rows <- pt_negative_swe_count(snotel_swe_obs$raw_swe_in)
invalid_negative_cdec_swe3_rows <- pt_negative_swe_count(cdec_swe_3_obs$raw_swe_in)
invalid_negative_cdec_swe82_rows <- pt_negative_swe_count(cdec_swe_82_obs$raw_swe_in)
invalid_negative_cdec_swe_rows <- invalid_negative_cdec_swe3_rows + invalid_negative_cdec_swe82_rows
invalid_negative_swe_rows <- invalid_negative_snotel_swe_rows + invalid_negative_cdec_swe_rows

invalid_high_snotel_swe_rows <- pt_high_swe_count(snotel_swe_obs$raw_swe_in)
invalid_high_cdec_swe3_rows <- pt_high_swe_count(cdec_swe_3_obs$raw_swe_in)
invalid_high_cdec_swe82_rows <- pt_high_swe_count(cdec_swe_82_obs$raw_swe_in)
invalid_high_cdec_swe_rows <- invalid_high_cdec_swe3_rows + invalid_high_cdec_swe82_rows
invalid_high_swe_rows <- invalid_high_snotel_swe_rows + invalid_high_cdec_swe_rows

snotel_swe_valid <- snotel_swe_obs |>
  dplyr::filter(!is.na(.data$swe_in))

awdb_swe_qa <- snow_validate_provider_observations(
  observations = snotel_swe_valid,
  provider_id = "nrcs_snotel",
  expected_station_uids = snotel_stations$station_uid,
  min_rows = qa_min_snotel_wteq_rows,
  min_sites = qa_min_snotel_sites,
  fetch_start_date = FETCH_START_DATE,
  fetch_end_date = FETCH_END_DATE,
  max_valid_swe_in = MAX_VALID_SWE_IN
)

awdb_depth_problems <- character()
awdb_depth_sites <- dplyr::n_distinct(snotel_depth_obs$station_uid)
if (nrow(snotel_depth_obs) < qa_min_snotel_snwd_rows) {
  awdb_depth_problems <- c(
    awdb_depth_problems,
    paste0(
      "SNWD rows too low: ",
      nrow(snotel_depth_obs),
      " < ",
      qa_min_snotel_snwd_rows
    )
  )
}
if (awdb_depth_sites < qa_min_snotel_sites) {
  awdb_depth_problems <- c(
    awdb_depth_problems,
    paste0(
      "SNWD sites too low: ",
      awdb_depth_sites,
      " < ",
      qa_min_snotel_sites
    )
  )
}

awdb_provider_problems <- unique(c(
  if (!isTRUE(awdb_attempt$completed)) awdb_attempt$failure_reason else character(),
  awdb_swe_qa$problems,
  awdb_depth_problems
))
awdb_provider_success <- isTRUE(awdb_attempt$completed) &&
  length(awdb_provider_problems) == 0L

cdec_swe_valid <- cdec_swe_obs |>
  dplyr::filter(!is.na(.data$swe_in))

cdec_provider_qa <- snow_validate_provider_observations(
  observations = cdec_swe_valid,
  provider_id = "cdec_snow_sensor",
  expected_station_uids = cdec_stations$station_uid,
  min_rows = qa_min_cdec_swe_rows,
  min_sites = qa_min_cdec_sites,
  fetch_start_date = FETCH_START_DATE,
  fetch_end_date = FETCH_END_DATE,
  max_valid_swe_in = MAX_VALID_SWE_IN
)

cdec_provider_problems <- unique(c(
  if (!isTRUE(cdec_attempt$completed)) cdec_attempt$failure_reason else character(),
  cdec_provider_qa$problems
))
cdec_provider_success <- isTRUE(cdec_attempt$completed) &&
  length(cdec_provider_problems) == 0L

provider_results <- list(
  nrcs_snotel = snow_provider_result(
    provider_id = "nrcs_snotel",
    success = awdb_provider_success,
    fetch_status = if (isTRUE(awdb_attempt$completed) &&
        nrow(snotel_wteq) > 0L &&
        nrow(snotel_snwd) > 0L) "success" else "failed",
    qa_status = if (!isTRUE(awdb_attempt$completed)) {
      "not_run"
    } else if (awdb_provider_success) {
      "passed"
    } else {
      "failed"
    },
    observations = snotel_swe_valid,
    depth_observations = snotel_depth_obs,
    metrics = list(
      awdb_preflight = awdb_preflight,
      wteq_rows_returned = nrow(snotel_wteq),
      snwd_rows_returned = nrow(snotel_snwd),
      valid_wteq_rows = nrow(snotel_swe_valid),
      valid_snwd_rows = nrow(snotel_depth_obs),
      invalid_negative_swe_rows = invalid_negative_snotel_swe_rows,
      invalid_high_swe_rows = invalid_high_snotel_swe_rows
    ),
    qa = c(
      awdb_swe_qa,
      list(
        min_station_fraction = qa_min_snotel_station_fraction,
        min_row_fraction = qa_min_snotel_row_fraction,
        min_depth_rows = qa_min_snotel_snwd_rows,
        observed_depth_rows = nrow(snotel_depth_obs),
        observed_depth_sites = awdb_depth_sites,
        depth_station_coverage_fraction = awdb_depth_sites /
          snotel_completeness$indexed_station_count,
        depth_row_coverage_fraction = nrow(snotel_depth_obs) /
          snotel_requested_station_days
      )
    ),
    failure_reason = if (awdb_provider_success) {
      NA_character_
    } else {
      paste(awdb_provider_problems, collapse = "; ")
    },
    fetch_started_at_utc = awdb_fetch_started_at_utc,
    fetch_completed_at_utc = awdb_fetch_completed_at_utc
  ),
  cdec_snow_sensor = snow_provider_result(
    provider_id = "cdec_snow_sensor",
    success = cdec_provider_success,
    fetch_status = if (isTRUE(cdec_attempt$completed) &&
        (nrow(cdec_swe_3) > 0L || nrow(cdec_swe_82) > 0L)) "success" else "failed",
    qa_status = if (!isTRUE(cdec_attempt$completed)) {
      "not_run"
    } else if (cdec_provider_success) {
      "passed"
    } else {
      "failed"
    },
    observations = cdec_swe_valid,
    metrics = list(
      selected_swe_rows = nrow(cdec_swe_valid),
      sensor3_rows_returned = nrow(cdec_swe_3),
      sensor82_rows_returned = nrow(cdec_swe_82),
      invalid_negative_swe_rows = invalid_negative_cdec_swe_rows,
      invalid_high_swe_rows = invalid_high_cdec_swe_rows
    ),
    qa = c(
      cdec_provider_qa,
      list(
        min_station_fraction = qa_min_cdec_station_fraction,
        min_row_fraction = qa_min_cdec_row_fraction
      )
    ),
    failure_reason = if (cdec_provider_success) {
      NA_character_
    } else {
      paste(cdec_provider_problems, collapse = "; ")
    },
    fetch_started_at_utc = cdec_fetch_started_at_utc,
    fetch_completed_at_utc = cdec_fetch_completed_at_utc
  )
)

for (provider_id in names(provider_results)) {
  result <- provider_results[[provider_id]]
  if (isTRUE(result$success)) {
    message(
      "Provider success: ",
      provider_id,
      "; QA passed; fresh trace rows = ",
      nrow(result$observations),
      "; sites = ",
      dplyr::n_distinct(result$observations$station_uid)
    )
  } else {
    message(
      "Provider failure: ",
      provider_id,
      "; fetch_status = ",
      result$fetch_status,
      "; qa_status = ",
      result$qa_status,
      "; reason = ",
      result$failure_reason
    )
  }
}

initial_refresh_decision <- snow_decide_refresh(provider_results)
if (!isTRUE(initial_refresh_decision$publish)) {
  stop(
    "Snow provider refresh refused before output construction: ",
    initial_refresh_decision$refusal_reason,
    call. = FALSE
  )
}

swe_obs <- dplyr::bind_rows(
  provider_results$nrcs_snotel$observations,
  provider_results$cdec_snow_sensor$observations
) |>
  dplyr::mutate(
    water_year = pt_water_year(.data$obs_date),
    water_day = pt_water_day(.data$obs_date),
    obs_date_local = as.character(.data$obs_date)
  ) |>
  dplyr::arrange(.data$station_uid, .data$obs_date)


load_snow_normal_medians <- function(path = IN_NORMAL_MEDIANS_CSV) {

  empty <- tibble::tibble(
    station_uid = character(),
    water_day = integer(),
    normal_min_years_for_popup = integer(),
    normal_fixed_wy_start = integer(),
    normal_fixed_wy_end = integer(),
    normal_fixed_label = character(),
    normal_fixed_full_years = integer(),
    normal_fixed_n_years = integer(),
    normal_fixed_support_ok = logical(),
    normal_fixed_median_swe_in = numeric(),
    normal_rolling_wy_start = integer(),
    normal_rolling_wy_end = integer(),
    normal_rolling_label = character(),
    normal_rolling_full_years = integer(),
    normal_rolling_n_years = integer(),
    normal_rolling_support_ok = logical(),
    normal_rolling_median_swe_in = numeric()
  )

  if (!file.exists(path)) {
    message("SWE normal medians not found; popup % median row will be unavailable: ", path)
    return(empty)
  }

  out <- tryCatch(
    readr::read_csv(path, show_col_types = FALSE),
    error = function(e) {
      message("Could not read SWE normal medians; popup % median row will be unavailable: ", conditionMessage(e))
      empty
    }
  )

  needed <- c("station_uid", "water_day")
  if (!all(needed %in% names(out))) {
    message("SWE normal medians file is missing required columns; popup % median row will be unavailable.")
    return(empty)
  }

  out |>
    dplyr::transmute(
      station_uid = pt_chr(.data$station_uid),
      water_day = suppressWarnings(as.integer(.data$water_day)),
      normal_min_years_for_popup = suppressWarnings(as.integer(.data$normal_min_years_for_popup)),
      normal_fixed_wy_start = suppressWarnings(as.integer(.data$normal_fixed_wy_start)),
      normal_fixed_wy_end = suppressWarnings(as.integer(.data$normal_fixed_wy_end)),
      normal_fixed_label = pt_chr(.data$normal_fixed_label),
      normal_fixed_full_years = suppressWarnings(as.integer(.data$normal_fixed_full_years)),
      normal_fixed_n_years = suppressWarnings(as.integer(.data$normal_fixed_n_years)),
      normal_fixed_support_ok = tolower(pt_chr(.data$normal_fixed_support_ok)) %in% c("true", "t", "1", "yes", "y"),
      normal_fixed_median_swe_in = pt_num(.data$normal_fixed_median_swe_in),
      normal_rolling_wy_start = suppressWarnings(as.integer(.data$normal_rolling_wy_start)),
      normal_rolling_wy_end = suppressWarnings(as.integer(.data$normal_rolling_wy_end)),
      normal_rolling_label = pt_chr(.data$normal_rolling_label),
      normal_rolling_full_years = suppressWarnings(as.integer(.data$normal_rolling_full_years)),
      normal_rolling_n_years = suppressWarnings(as.integer(.data$normal_rolling_n_years)),
      normal_rolling_support_ok = tolower(pt_chr(.data$normal_rolling_support_ok)) %in% c("true", "t", "1", "yes", "y"),
      normal_rolling_median_swe_in = pt_num(.data$normal_rolling_median_swe_in)
    ) |>
    dplyr::filter(!is.na(.data$station_uid), !is.na(.data$water_day))
}

# ==== 12. Build latest point feed ===========================================

latest_swe <- latest_and_delta(swe_obs)
latest_snwd <- latest_depth(snotel_depth_obs)
normal_medians <- load_snow_normal_medians(IN_NORMAL_MEDIANS_CSV)

latest <- stations |>
  dplyr::left_join(latest_swe, by = "station_uid") |>
  dplyr::left_join(latest_snwd, by = "station_uid") |>
  dplyr::mutate(
    latest_swe_water_day = pt_water_day(.data$latest_swe_date_local)
  ) |>
  dplyr::left_join(
    normal_medians,
    by = c("station_uid", "latest_swe_water_day" = "water_day")
  ) |>
  dplyr::mutate(
    normal_fixed_pct_median_swe = dplyr::if_else(
      !is.na(.data$latest_swe_in) & !is.na(.data$latest_swe_age_days) & .data$latest_swe_age_days <= STALE_DAYS &
        .data$normal_fixed_support_ok & !is.na(.data$normal_fixed_median_swe_in) & .data$normal_fixed_median_swe_in > 0,
      100 * .data$latest_swe_in / .data$normal_fixed_median_swe_in,
      NA_real_
    ),
    normal_rolling_pct_median_swe = dplyr::if_else(
      !is.na(.data$latest_swe_in) & !is.na(.data$latest_swe_age_days) & .data$latest_swe_age_days <= STALE_DAYS &
        .data$normal_rolling_support_ok & !is.na(.data$normal_rolling_median_swe_in) & .data$normal_rolling_median_swe_in > 0,
      100 * .data$latest_swe_in / .data$normal_rolling_median_swe_in,
      NA_real_
    ),
    latest_swe_value_class = dplyr::case_when(
      is.na(.data$latest_swe_in) ~ "no_valid_current_wy_swe",
      .data$latest_swe_in < 0 ~ "invalid_negative_swe",
      .data$latest_swe_in == 0 ~ "zero",
      .data$latest_swe_in > 0 ~ "positive",
      TRUE ~ "unknown"
    ),
    latest_swe_staleness_class = dplyr::case_when(
      is.na(.data$latest_swe_age_days) ~ "no_valid_current_wy_swe",
      .data$latest_swe_age_days <= 2 ~ "fresh_0_2_days",
      .data$latest_swe_age_days <= STALE_DAYS ~ paste0("recent_3_", STALE_DAYS, "_days"),
      .data$latest_swe_age_days <= VERY_STALE_DAYS ~ paste0("stale_", STALE_DAYS + 1L, "_", VERY_STALE_DAYS, "_days"),
      TRUE ~ paste0("very_stale_gt_", VERY_STALE_DAYS, "_days")
    ),
    latest_swe_report_status = dplyr::case_when(
      is.na(.data$latest_swe_in) & in_low_snow_reporting_season ~ "outside_snow_season_no_recent_report",
      is.na(.data$latest_swe_in) ~ "missing_recent_value",
      .data$latest_swe_in < 0 ~ "invalid_negative_swe",
      !is.na(.data$latest_swe_age_days) & .data$latest_swe_age_days > VERY_STALE_DAYS ~ "stale_last_value",
      .data$latest_swe_in == 0 ~ "reported_zero",
      .data$latest_swe_in > 0 ~ "reported_positive",
      TRUE ~ "unknown"
    ),
    latest_swe_display = dplyr::case_when(
      is.na(.data$latest_swe_in) ~ "No valid current-WY SWE reported; do not assume zero.",
      TRUE ~ paste0(
        pt_fmt_num(.data$latest_swe_in, 1, " in"),
        " on ",
        pt_fmt_date_friendly(.data$latest_swe_date_local)
      )
    ),
    latest_snow_depth_display = dplyr::case_when(
      is.na(.data$latest_snow_depth_in) ~ NA_character_,
      TRUE ~ paste0(
        pt_fmt_num(.data$latest_snow_depth_in, 1, " in"),
        " on ",
        pt_fmt_date_friendly(.data$latest_snow_depth_date_local)
      )
    ),
    feed_build_date_local = as.character(TODAY_LOCAL),
    feed_build_time_local = format(lubridate::with_tz(Sys.time(), LOCAL_TZ), "%Y-%m-%d %I:%M %p %Z"),
    current_water_year = CURRENT_WY,
    fetch_start_date = as.character(FETCH_START_DATE),
    fetch_end_date = as.character(FETCH_END_DATE)
  ) |>
  dplyr::transmute(
    station_uid,
    live_provider_key,
    provider,
    source_system,
    station_type,
    station_type_label,
    provider_station_id,
    station_name,
    state,
    county,
    river_basin,
    huc,
    elevation_ft,
    latitude,
    longitude,
    period_of_record,
    station_status,
    official_station_url,
    official_data_url,
    latest_swe_in,
    latest_swe_date_local,
    latest_swe_water_day,
    latest_swe_age_days,
    latest_swe_value_class,
    latest_swe_staleness_class,
    latest_swe_report_status,
    latest_swe_display,
    latest_swe_source_element,
    latest_swe_source_class,
    latest_swe_source_label,
    latest_swe_source_note,
    swe_delta_1day_in,
    swe_delta_2day_in,
    swe_delta_3day_in,
    swe_delta_7day_in,
    swe_delta_1day_source_class,
    swe_delta_2day_source_class,
    swe_delta_3day_source_class,
    swe_delta_7day_source_class,
    swe_delta_suppressed_stale_latest,
    swe_delta_suppressed_reason,
    latest_snow_depth_in,
    latest_snow_depth_date_local,
    latest_snow_depth_display,
    n_current_wy_swe_obs,
    n_current_wy_swe_zero_obs,
    n_current_wy_swe_positive_obs,
    normal_fixed_pct_median_swe,
    normal_fixed_median_swe_in,
    normal_fixed_n_years,
    normal_fixed_full_years,
    normal_fixed_support_ok,
    normal_fixed_label,
    normal_rolling_pct_median_swe,
    normal_rolling_median_swe_in,
    normal_rolling_n_years,
    normal_rolling_full_years,
    normal_rolling_support_ok,
    normal_rolling_label,
    normal_min_years_for_popup,
    current_water_year,
    fetch_start_date,
    fetch_end_date,
    feed_build_date_local,
    feed_build_time_local
  ) |>
  dplyr::arrange(.data$live_provider_key, .data$station_name, .data$provider_station_id)

# ==== 13. Build current-water-year trace ====================================

wy_trace <- swe_obs |>
  dplyr::left_join(
    stations |>
      dplyr::select(
        "station_uid",
        "live_provider_key",
        "provider",
        "provider_station_id",
        "station_name"
      ) |>
      dplyr::rename(
        provider_index = provider,
        provider_station_id_index = provider_station_id,
        station_name_index = station_name
      ),
    by = "station_uid"
  ) |>
  dplyr::transmute(
    station_uid,
    live_provider_key,
    provider = dplyr::coalesce(.data$provider, .data$provider_index),
    provider_station_id = dplyr::coalesce(.data$provider_station_id, .data$provider_station_id_index),
    station_name = dplyr::coalesce(.data$station_name, .data$station_name_index),
    water_year,
    water_day,
    obs_date_local,
    swe_in,
    source_element,
    swe_source_class,
    swe_source_label,
    swe_source_note
  ) |>
  dplyr::arrange(.data$station_uid, .data$obs_date_local)

required_latest_columns <- names(latest)
required_trace_columns <- names(wy_trace)

for (provider_id in names(provider_results)) {
  result <- provider_results[[provider_id]]
  provider_latest <- latest |>
    dplyr::filter(.data$live_provider_key == provider_id)
  provider_trace <- wy_trace |>
    dplyr::filter(.data$live_provider_key == provider_id)

  if (!isTRUE(result$success)) {
    provider_latest <- provider_latest |>
      dplyr::filter(!is.na(.data$latest_swe_in))
  }

  result$latest_rows <- provider_latest
  result$trace_rows <- provider_trace
  provider_results[[provider_id]] <- result
}

snow_output_paths <- c(
  latest_geojson = OUT_LATEST_GEOJSON,
  latest_summary = OUT_LATEST_SUMMARY,
  trace_csv = OUT_WY_TRACE_CSV,
  trace_summary = OUT_WY_TRACE_SUMRY
)

prior_outputs <- NULL
if (identical(initial_refresh_decision$mode, "partial")) {
  message(
    "Partial refresh candidate: loading and validating all four current local snow outputs."
  )
  prior_outputs <- snow_validate_prior_outputs(
    paths = snow_output_paths,
    stations = stations,
    current_water_year = CURRENT_WY,
    max_valid_swe_in = MAX_VALID_SWE_IN,
    required_latest_columns = required_latest_columns,
    required_trace_columns = required_trace_columns,
    latest_prototype = latest
  )

  if (!isTRUE(prior_outputs$valid)) {
    stop(
      "Partial refresh refused because last-known-good snow outputs are invalid: ",
      paste(prior_outputs$problems, collapse = "; "),
      call. = FALSE
    )
  }

  # Use the same floor for assembly, the QA summary and staged readback.
  # Require every retained row plus the fresh provider's full minimum.
  # An explicit absolute combined limit remains binding.
  failed <- initial_refresh_decision$failed_provider_ids
  fresh <- initial_refresh_decision$successful_provider_ids
  retained_rows <- sum(prior_outputs$trace$live_provider_key == failed)
  included_min <- retained_rows + provider_results[[fresh]]$qa$min_rows
  qa_min_trace_rows <- if (nzchar(trimws(Sys.getenv("SNOW_PILLOW_QA_MIN_CURRENT_WY_TRACE_ROWS")))) {
    max(qa_min_trace_rows, included_min)
  } else {
    included_min
  }
}

resolved_refresh <- snow_resolve_publication(
  provider_results = provider_results,
  prior_outputs = prior_outputs,
  stations = stations,
  current_water_year = CURRENT_WY,
  max_valid_swe_in = MAX_VALID_SWE_IN,
  min_trace_rows = qa_min_trace_rows,
  min_latest_swe_rows = qa_min_latest_swe_rows,
  required_latest_columns = required_latest_columns,
  required_trace_columns = required_trace_columns
)

if (!isTRUE(resolved_refresh$publish)) {
  stop(
    "Snow refresh refused before output replacement: ",
    resolved_refresh$refusal_reason,
    call. = FALSE
  )
}

latest <- resolved_refresh$latest
wy_trace <- resolved_refresh$trace

message(
  "Refresh decision: ",
  resolved_refresh$decision$mode,
  "; ",
  paste(
    paste0(
      names(resolved_refresh$decision$actions),
      "=",
      unname(resolved_refresh$decision$actions)
    ),
    collapse = "; "
  )
)
for (provider_id in names(provider_results)) {
  carried <- resolved_refresh$carry_counts[[provider_id]]
  message(
    "Provider publication: ",
    provider_id,
    "; action = ",
    resolved_refresh$decision$actions[[provider_id]],
    "; fresh trace rows = ",
    nrow(provider_results[[provider_id]]$trace_rows),
    "; carried-forward trace rows = ",
    carried$trace_rows
  )
}

# ==== 14. Summary objects ====================================================

status_counts <- latest |>
  dplyr::count(.data$latest_swe_report_status, name = "n") |>
  dplyr::arrange(.data$latest_swe_report_status)

provider_counts <- latest |>
  dplyr::count(.data$live_provider_key, .data$latest_swe_report_status, name = "n") |>
  dplyr::arrange(.data$live_provider_key, .data$latest_swe_report_status)

cdec_selected_source_counts <- latest |>
  dplyr::filter(
    .data$live_provider_key == "cdec_snow_sensor",
    !is.na(.data$latest_swe_source_class)
  ) |>
  dplyr::count(
    swe_source_class = .data$latest_swe_source_class,
    swe_source_label = .data$latest_swe_source_label,
    name = "stations"
  ) |>
  dplyr::arrange(.data$swe_source_class, .data$swe_source_label)

cdec_trace_source_counts <- wy_trace |>
  dplyr::filter(.data$live_provider_key == "cdec_snow_sensor") |>
  dplyr::count(.data$swe_source_class, .data$swe_source_label, name = "rows") |>
  dplyr::arrange(.data$swe_source_class, .data$swe_source_label)

build_time_utc <- snow_utc_now()
build_time_local <- format(
  lubridate::with_tz(Sys.time(), LOCAL_TZ),
  "%Y-%m-%d %I:%M %p %Z"
)
refresh_metadata <- snow_build_refresh_metadata(
  provider_results = provider_results,
  resolved = resolved_refresh,
  build_time_utc = build_time_utc
)

summary_obj <- list(
  layer = "Snow pillows / SWE latest",
  build_time_local = build_time_local,
  build_date_local = as.character(TODAY_LOCAL),
  local_time_zone = LOCAL_TZ,
  current_water_year = CURRENT_WY,
  fetch_start_date = as.character(FETCH_START_DATE),
  fetch_end_date = as.character(FETCH_END_DATE),
  station_rows = nrow(stations),
  latest_geojson_rows = nrow(latest),
  current_wy_trace_rows = nrow(wy_trace),
  snotel_wteq_rows_returned = nrow(snotel_wteq),
  snotel_snwd_rows_returned = nrow(snotel_snwd),
  cdec_swe_rows_returned = nrow(cdec_swe_obs),
  cdec_sensor3_rows_returned = nrow(cdec_swe_3),
  cdec_sensor82_rows_returned = nrow(cdec_swe_82),
  cdec_raw_tail_days = CDEC_RAW_TAIL_DAYS,
  normal_medians_file_exists = file.exists(IN_NORMAL_MEDIANS_CSV),
  normal_medians_rows_loaded = nrow(normal_medians),
  normal_fixed_label = paste(stats::na.omit(unique(normal_medians$normal_fixed_label)), collapse = "; "),
  normal_rolling_label = paste(stats::na.omit(unique(normal_medians$normal_rolling_label)), collapse = "; "),
  latest_rows_with_fixed_pct_median = sum(!is.na(latest$normal_fixed_pct_median_swe)),
  latest_rows_with_rolling_pct_median = sum(!is.na(latest$normal_rolling_pct_median_swe)),
  cdec_selected_latest_source_counts = cdec_selected_source_counts,
  cdec_trace_source_counts = cdec_trace_source_counts,
  max_valid_swe_in = MAX_VALID_SWE_IN,
  invalid_negative_snotel_swe_rows_excluded = invalid_negative_snotel_swe_rows,
  invalid_negative_cdec_swe_rows_excluded = invalid_negative_cdec_swe_rows,
  invalid_negative_swe_rows_excluded = invalid_negative_swe_rows,
  invalid_high_snotel_swe_rows_excluded = invalid_high_snotel_swe_rows,
  invalid_high_cdec_swe_rows_excluded = invalid_high_cdec_swe_rows,
  invalid_high_swe_rows_excluded = invalid_high_swe_rows,
  rows_with_latest_swe = sum(!is.na(latest$latest_swe_in)),
  rows_without_latest_swe = sum(is.na(latest$latest_swe_in)),
  rows_reported_zero = sum(latest$latest_swe_report_status == "reported_zero", na.rm = TRUE),
  rows_reported_positive = sum(latest$latest_swe_report_status == "reported_positive", na.rm = TRUE),
  rows_missing_recent_value = sum(latest$latest_swe_report_status == "missing_recent_value", na.rm = TRUE),
  rows_outside_snow_season_no_recent_report = sum(latest$latest_swe_report_status == "outside_snow_season_no_recent_report", na.rm = TRUE),
  rows_stale_last_value = sum(latest$latest_swe_report_status == "stale_last_value", na.rm = TRUE),
  rows_with_1day_delta = sum(!is.na(latest$swe_delta_1day_in)),
  rows_with_3day_delta = sum(!is.na(latest$swe_delta_3day_in)),
  rows_with_7day_delta = sum(!is.na(latest$swe_delta_7day_in)),
  rows_with_1day_delta_current_display = sum(!is.na(latest$swe_delta_1day_in)),
  rows_with_3day_delta_current_display = sum(!is.na(latest$swe_delta_3day_in)),
  rows_with_7day_delta_current_display = sum(!is.na(latest$swe_delta_7day_in)),
  rows_suppressed_delta_stale_latest = sum(latest$swe_delta_suppressed_stale_latest, na.rm = TRUE),
  delta_stale_suppression_days = STALE_DAYS,
  awdb_preflight_enabled = isTRUE(awdb_preflight$enabled),
  awdb_preflight_passed = isTRUE(awdb_preflight$passed),
  awdb_preflight_element_code = awdb_preflight$element_code,
  awdb_preflight_station_triplets_tested = awdb_preflight$station_triplets_tested,
  awdb_preflight_rows_returned = awdb_preflight$rows_returned,
  awdb_preflight_message = awdb_preflight$message,
  refresh = refresh_metadata,
  status_counts = status_counts,
  provider_status_counts = provider_counts,
  data_notes = c(
    "Missing SWE is not interpreted as zero.",
    "Zero SWE is shown only when the provider returned a numeric 0.",
    paste0("For CDEC/CCSS, SNO ADJ (#82) is preferred; SNOW WC (#3) fills only a limited unrevised tail up to ", CDEC_RAW_TAIL_DAYS, " days or acts as fallback if no #82 is available."),
    paste0("Negative provider SWE values and values above ", MAX_VALID_SWE_IN, " in are treated as invalid/missing and excluded from latest/trace products."),
    paste0("Recent-change deltas are suppressed when the latest SWE observation is older than ", STALE_DAYS, " days."),
    "When exactly one provider fails retrieval or QA, valid prior rows for that provider are carried forward unchanged while the healthy provider refreshes.",
    "A partial refresh is refused if all four prior snow outputs cannot be parsed and validated or if valid prior rows for the failed provider are unavailable.",
    "Popup % median values use station/day median SWE denominators from WY1991-WY2020 and the rolling 30 complete water years when support is sufficient and the denominator is greater than zero.",
    "Observation values are daily; browser-facing observation fields use local date labels rather than UTC/Z timestamps."
  )
)

trace_summary_obj <- list(
  layer = "Snow pillows / SWE current water-year trace",
  build_time_local = summary_obj$build_time_local,
  build_date_local = summary_obj$build_date_local,
  local_time_zone = LOCAL_TZ,
  current_water_year = CURRENT_WY,
  fetch_start_date = as.character(FETCH_START_DATE),
  fetch_end_date = as.character(FETCH_END_DATE),
  current_wy_trace_rows = nrow(wy_trace),
  stations_with_trace_rows = dplyr::n_distinct(wy_trace$station_uid),
  providers = sort(unique(wy_trace$live_provider_key)),
  cdec_raw_tail_days = CDEC_RAW_TAIL_DAYS,
  cdec_trace_source_counts = cdec_trace_source_counts,
  refresh = refresh_metadata
)

latest_swe_rows <- sum(!is.na(latest$latest_swe_in))

summary_obj$qa_guardrails <- list(
  disabled = FALSE,
  expected_fetch_days = expected_fetch_days,
  expected_snotel_station_days = snotel_requested_station_days,
  expected_cdec_station_days = cdec_requested_station_days,
  min_snotel_station_fraction = qa_min_snotel_station_fraction,
  min_snotel_row_fraction = qa_min_snotel_row_fraction,
  min_cdec_station_fraction = qa_min_cdec_station_fraction,
  min_cdec_row_fraction = qa_min_cdec_row_fraction,
  min_snotel_wteq_rows = qa_min_snotel_wteq_rows,
  min_snotel_snwd_rows = qa_min_snotel_snwd_rows,
  min_cdec_swe_rows = qa_min_cdec_swe_rows,
  min_snotel_sites = qa_min_snotel_sites,
  min_cdec_sites = qa_min_cdec_sites,
  min_current_wy_trace_rows = qa_min_trace_rows,
  min_latest_swe_rows = qa_min_latest_swe_rows,
  observed_snotel_wteq_rows = nrow(snotel_wteq),
  observed_snotel_snwd_rows = nrow(snotel_snwd),
  observed_cdec_swe_rows = nrow(cdec_swe_obs),
  observed_cdec_sensor3_rows = nrow(cdec_swe_3),
  observed_cdec_sensor82_rows = nrow(cdec_swe_82),
  observed_current_wy_trace_rows = nrow(wy_trace),
  observed_latest_swe_rows = latest_swe_rows,
  provider_qa = list(
    nrcs_snotel = provider_results$nrcs_snotel$qa,
    cdec_snow_sensor = provider_results$cdec_snow_sensor$qa
  ),
  combined_output_qa = resolved_refresh$combined_qa
)

# ==== 15. Stage, validate, and replace outputs ===============================

snow_stage_and_promote_outputs(
  final_paths = snow_output_paths,
  write_staged = function(staged_paths) {
    write_point_geojson(latest, staged_paths[["latest_geojson"]])

    jsonlite::write_json(
      summary_obj,
      path = staged_paths[["latest_summary"]],
      auto_unbox = TRUE,
      na = "null",
      null = "null",
      pretty = TRUE,
      digits = 8
    )

    readr::write_csv(wy_trace, staged_paths[["trace_csv"]])

    jsonlite::write_json(
      trace_summary_obj,
      path = staged_paths[["trace_summary"]],
      auto_unbox = TRUE,
      na = "null",
      null = "null",
      pretty = TRUE,
      digits = 8
    )
  },
  validate_staged = function(staged_paths) {
    snow_validate_staged_outputs(
      paths = staged_paths,
      stations = stations,
      current_water_year = CURRENT_WY,
      max_valid_swe_in = MAX_VALID_SWE_IN,
      min_trace_rows = qa_min_trace_rows,
      min_latest_swe_rows = qa_min_latest_swe_rows,
      required_latest_columns = required_latest_columns,
      required_trace_columns = required_trace_columns,
      latest_prototype = latest
    )
  }
)

# ==== 16. Console QA =========================================================

message("\nSnow pillow latest-feed summary:")
message("  Stations:                 ", nrow(stations))
message("  Latest GeoJSON rows:      ", nrow(latest))
message("  Current-WY trace rows:    ", nrow(wy_trace))
message("  Rows with latest SWE:     ", sum(!is.na(latest$latest_swe_in)))
message("  Rows without latest SWE:  ", sum(is.na(latest$latest_swe_in)))
message("  Reported zero rows:       ", sum(latest$latest_swe_report_status == "reported_zero", na.rm = TRUE))
message("  Reported positive rows:   ", sum(latest$latest_swe_report_status == "reported_positive", na.rm = TRUE))
message("  Invalid negative obs rows excluded: ", invalid_negative_swe_rows)
message("  Invalid high obs rows excluded (> ", MAX_VALID_SWE_IN, " in): ", invalid_high_swe_rows)
message("  Rows with 1-day SWE delta: ", sum(!is.na(latest$swe_delta_1day_in)))
message("  Rows with 3-day SWE delta: ", sum(!is.na(latest$swe_delta_3day_in)))
message("  Rows with 7-day SWE delta: ", sum(!is.na(latest$swe_delta_7day_in)))
message("  Rows with stale-latest deltas suppressed: ", sum(latest$swe_delta_suppressed_stale_latest, na.rm = TRUE))
message("  AWDB preflight: ", awdb_preflight$message)
message("    SNOTEL invalid negative obs:      ", invalid_negative_snotel_swe_rows)
message("    CDEC invalid negative selected obs: ", invalid_negative_cdec_swe_rows)
message("    CDEC #3 invalid negative obs:     ", invalid_negative_cdec_swe3_rows)
message("    CDEC #82 invalid negative obs:    ", invalid_negative_cdec_swe82_rows)
message("    SNOTEL invalid high obs:          ", invalid_high_snotel_swe_rows)
message("    CDEC invalid high selected obs:   ", invalid_high_cdec_swe_rows)
message("    CDEC #3 invalid high obs:        ", invalid_high_cdec_swe3_rows)
message("    CDEC #82 invalid high obs:       ", invalid_high_cdec_swe82_rows)
message("  Missing recent rows:      ", sum(latest$latest_swe_report_status == "missing_recent_value", na.rm = TRUE))
message("  Stale last-value rows:    ", sum(latest$latest_swe_report_status == "stale_last_value", na.rm = TRUE))
message(
  "  NRCS completeness gate:   ",
  qa_min_snotel_sites,
  "/",
  nrow(snotel_stations),
  " sites; ",
  qa_min_snotel_wteq_rows,
  "/",
  snotel_requested_station_days,
  " station-days"
)
message(
  "  CDEC completeness gate:   ",
  qa_min_cdec_sites,
  "/",
  nrow(cdec_stations),
  " sites; ",
  qa_min_cdec_swe_rows,
  "/",
  cdec_requested_station_days,
  " station-days"
)
message("  QA min latest SWE rows:   ", qa_min_latest_swe_rows)
message("  QA min trace rows:        ", qa_min_trace_rows)
message("\nLatest SWE report-status counts:")
print(status_counts, n = Inf)
message("\nLatest SWE provider/status counts:")
print(provider_counts, n = Inf)
message("\nWrote:")
message("  ", OUT_LATEST_GEOJSON)
message("  ", OUT_LATEST_SUMMARY)
message("  ", OUT_WY_TRACE_CSV)
message("  ", OUT_WY_TRACE_SUMRY)

if (!is.null(daily_http) && daily_http$interrupted()) {
  # The supervisor verifies the independently metered component and staged files.
  quit(save = "no", status = 74L)
}
message("\nDone: snow pillow / SWE latest feed build complete.")
