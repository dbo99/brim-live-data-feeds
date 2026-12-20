#!/usr/bin/env Rscript
# Offline input adapter for the Pages transaction test. Execute the real builder
# from standardization through staged replacement. Never evaluate fetch calls.
suppressPackageStartupMessages({
  library(dplyr)
  library(lubridate)
  library(purrr)
  library(readr)
  library(stringr)
  library(tibble)
})
args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) %in% 3:4, !file.exists(args[1]))
instant <- as.POSIXct(args[2], tz = "America/Los_Angeles")
mode <- match.arg(args[3], c("full", "held", "short", "invalid", "recover", "correct"))
root <- getwd()
source("scripts/snow_pillow_partial_refresh_helpers.R")
program <- as.list(parse("scripts/build_snow_pillow_latest.R"))
position <- function(name) {
  index <- which(vapply(program, function(x) {
    is.call(x) && identical(x[[1]], quote(`<-`)) && identical(x[[2]], as.name(name))
  }, logical(1)))
  stopifnot(length(index) == 1L)
  index
}
stopifnot(dir.create(args[1], recursive = TRUE))
setwd(args[1])
Sys.time <- function() instant
Sys.getenv <- function(x, unset = "") unset
eval(as.expression(program[position("STATION_INDEX_CSV"):position("first_existing_col")]))
STATION_INDEX_CSV <- file.path(root, STATION_INDEX_CSV)
if (length(args) == 4L) {
  for (path in c(OUT_LATEST_GEOJSON, OUT_LATEST_SUMMARY, OUT_WY_TRACE_CSV, OUT_WY_TRACE_SUMRY)) {
    stopifnot(file.copy(file.path(args[4], path), path))
  }
}
eval(as.expression(program[position("select_cdec_swe_source"):position("empty_awdb_preflight")]))
days <- seq(FETCH_START_DATE, FETCH_END_DATE, by = "day")
grid <- function(sites) {
  index <- rep(seq_len(nrow(sites)), each = length(days))
  tibble(provider_station_id = sites$provider_station_id[index],
         obs_date = rep(days, nrow(sites)), value = 0, index = index)
}
# A real zero, a screened spike, an old report and a station with no SWE.
snotel_wteq <- grid(snotel_stations) |>
  mutate(nrcs_station_triplet = snotel_stations$nrcs_station_triplet[index],
         value = if_else(index == 1 & obs_date == days[2], 999, 0)) |>
  filter(index != 2, index != 3 | obs_date <= days[3])
snotel_snwd <- mutate(snotel_wteq, value = 1)
awdb_preflight <- list(passed = TRUE, enabled = TRUE, element_code = "WTEQ")
awdb_attempt <- list(completed = TRUE)
awdb_fetch_started_at_utc <- awdb_fetch_completed_at_utc <- snow_utc_now()
cdec_fetch_started_at_utc <- cdec_fetch_completed_at_utc <- snow_utc_now()
cdec_attempt <- list(completed = mode != "held", failure_reason = "fixture unavailable")
cdec_swe_3 <- pt_empty_cdec()
cdec_swe_82 <- if (mode == "held") pt_empty_cdec() else grid(cdec_stations) |>
  filter(index != 1, index != 2 | obs_date != days[2])
if (mode == "short") cdec_swe_82 <- head(cdec_swe_82, 2L)
if (mode == "invalid") cdec_swe_82$value <- 999
if (mode == "correct") cdec_swe_82$value[1] <- 2
finish <- which(vapply(program, function(x) {
  is.call(x) && identical(x[[1]], as.name("snow_stage_and_promote_outputs"))
}, logical(1)))
stopifnot(length(finish) == 1L)
eval(as.expression(program[position("snotel_key"):finish]))
message("PASS ", mode, " staged ", nrow(wy_trace), " rows, floor ",
        summary_obj$qa_guardrails$min_current_wy_trace_rows)
