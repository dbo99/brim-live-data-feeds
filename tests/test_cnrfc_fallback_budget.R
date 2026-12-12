# Load only definitions and the two existing publication predicates; no producer entry point.
expr <- parse("scripts/build_cdec_reservoir_latest.R")
for (x in expr) {
  if (is.call(x) && identical(x[[1L]], as.name("<-")) &&
      is.call(x[[3L]]) && identical(x[[3L]][[1L]], as.name("function"))) eval(x)
}
cnrfc_fallback_storage_enabled <- TRUE
elapsed <- 0
proc.time <- function() c(elapsed = elapsed)
Sys.sleep <- function(seconds) elapsed <<- elapsed + seconds
reservoir_cdec <- list(check = function() invisible(NULL))
calls <- numeric()
html <- "Latest Observation - 12/10/2026 at 1:30 AM PST : 573.26 Ft | 0 Ac-Ft | 0% Total Capacity"
cdec_reservoir_transfer <- function(url, handle, timeout, control, transfer, route) {
  stopifnot(is.null(route), timeout > 0, timeout <= 30)
  calls <<- c(calls, timeout)
  if (grepl("timeout$", url)) {
    elapsed <<- elapsed + timeout
    stop("fixture timeout")
  }
  charToRaw(if (grepl("missing$", url)) "No observation" else html)
}
candidates <- function(ids) tibble::tibble(cdec_id = sprintf("station%03d", seq_along(ids)),
  cnrfc_obs_id_effective = cdec_id, cnrfc_obs_url = paste0("https://example.invalid/",ids))
run <- function(ids, budget, cap = 75L) {
  calls <<- numeric()
  elapsed <<- 0
  rows <- suppressWarnings(pt_fetch_cnrfc_fallback_storage_tbl(candidates(ids), cap, 0.25, deadline = budget))
  stopifnot(elapsed <= budget, nrow(rows) == length(ids))
  rows
}
x <- run(c("success", "missing"), 180)
stopifnot(identical(x$cnrfc_fallback_storage_af, c(0, NA_real_)),
          x$cnrfc_fallback_obs_datetime_utc[1] == "2026-12-10T09:30:00Z",
          x$cnrfc_fallback_status[2] == "No parseable storage observation")
x <- run(c("success","timeout","timeout"), 42)
stopifnot(x$cnrfc_fallback_storage_af[1] == 0, all(is.na(x$cnrfc_fallback_obs_datetime_utc[-1])),
          x$cnrfc_fallback_status[2] == "Fallback retrieval or parsing failed",
          x$cnrfc_fallback_status[3] == "Not queried", length(calls) == 3, tail(calls, 1) < 10)
x <- run(rep("timeout", 63), 180)
stopifnot(all(is.na(x$cnrfc_fallback_storage_af)), sum(x$cnrfc_fallback_status == "Not queried") == 60)
x <- run(c("success","success"), 0)
stopifnot(length(calls) == 0, all(x$cnrfc_fallback_status == "Not queried"))
x <- run(c("success","success"), 180, cap = 1L)
stopifnot(length(calls) == 1, x$cnrfc_fallback_status[2] == "Not queried")

# Exercise the real redirect loop using an injected transfer. The second hop
# receives only the time remaining in this attempt; credentials are unnecessary.
source("scripts/cdec_control.R", local = TRUE)
elapsed <- 0
hops <- 0L
transfer <- function(url, handle) {
  hops <<- hops + 1L
  stopifnot(hops == 1L)
  elapsed <<- elapsed + 2
  list(status_code = 302L, headers = charToRaw(paste0(
    "HTTP/1.1 302 Found\r\nLocation: https://example.invalid/next\r\n\r\n")))
}
err <- tryCatch({
  pt_fetch_text("https://example.invalid/start", retries = 2L, deadline = 2, transfer = transfer)
  ""
}, error = conditionMessage)
stopifnot(nzchar(err), hops == 1L, elapsed == 2)
# An optional fetch must never absorb a refusal from the protected transport.
reservoir_cdec <- list(check = function() stop("protected hold"))
pt_fetch_text <- function(...) stop("fixture failed")
stopifnot(identical(tryCatch(pt_fetch_one_cnrfc_fallback_storage("a", "a", "fixture", 1),
                             error = conditionMessage), "protected hold"))

# Even a successful optional observation cannot override the primary coverage floor.
latest_count <- 0L
min_latest_rows_to_publish <- 1L
allow_degraded_publish <- FALSE
floor_test <- Filter(function(x) is.call(x) && identical(x[[1L]], as.name("if")) &&
  "min_latest_rows_to_publish" %in% all.names(x[[2L]]) && "latest_count" %in% all.names(x[[2L]]), as.list(expr))
stopifnot(length(floor_test) == 1,
          grepl("too thin", tryCatch({eval(floor_test[[1L]]); ""}, error = conditionMessage)))
cat("Passed fallback success, physical timeout clipping, outage, missing, cap, exhausted budget and CDEC floor cases.\n")
