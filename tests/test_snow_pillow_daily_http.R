# Offline by default. The optional URL names a loopback-only fixture server.
source("scripts/snow_pillow_daily_http.R")
# This existing suite isolates SWE wire budgets and parsing. The shared-control
# integration tests run both R transports with real supervisor acknowledgements.
cdec_control <- function() {
  observed <- function(...) invisible(NULL)
  list(account = observed, begin = observed, observe = observed, check = observed, finish = observed)
}
awdb <- "https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data?x=1"
cdec <- "https://cdec.water.ca.gov/dynamicapp/req/JSONDataServlet?x=1"
refuses <- function(expr, pattern) {
  error <- tryCatch({ force(expr); NULL }, error = identity)
  stopifnot(inherits(error, "error"), grepl(pattern, conditionMessage(error)))
}
budget <- function(body, code = 200L, headers = raw()) {
  snow_daily_http(function(url, handle) list(content = body, status_code = code, headers = headers))
}
one <- budget(charToRaw("0"))
suppressMessages(for (i in seq_len(32)) stopifnot(length(one$get(awdb, 1)$content) == 1L))
refuses(one$get(awdb, 1), "attempt cap")
stopifnot(rawToChar(one$get(cdec, 1)$content) == "0")
one <- budget(raw())
suppressMessages(for (i in seq_len(288)) one$get(cdec, 1))
refuses(one$get(cdec, 1), "attempt cap")
one <- budget(raw(4 * 1024^2))
suppressMessages(for (i in seq_len(16)) one$get(cdec, 1))
refuses(one$get(awdb, 1), "aggregate body cap")
refuses(budget(raw())$get("https://example.invalid/", 1), "endpoint")

# Exercise the actual retry/parser/fallback callers without loading a live builder.
syntax <- as.list(parse("scripts/build_snow_pillow_latest.R"))
for (name in c("pt_chr", "pt_date", "pt_num", "pt_empty_cdec", "first_existing_col",
               "pt_fetch_text", "pt_json_from_url", "pt_parse_cdec_json_response", "fetch_cdec_swe")) {
  expr <- Filter(function(e) is.call(e) && identical(e[[1L]], quote(`<-`)) &&
                   identical(e[[2L]], as.name(name)), syntax)
  stopifnot(length(expr) == 1L)
  eval(expr[[1L]])
}
PT_FETCH_ATTEMPTS <- 3L
PT_FETCH_TIMEOUT_SEC <- 90L
CDEC_DAILY_INTERVAL <- "D"
LOCAL_TZ <- "America/Los_Angeles"
calls <- 0L
daily_http <- snow_daily_http(function(url, handle) {
  calls <<- calls + 1L
  body <- switch(calls, "retry", "[]", '[{"stationId":"AAA","date":"2026-11-24","value":0}]')
  list(status_code = if (calls == 1L) 500L else 200L, content = charToRaw(body), headers = raw())
})
saved <- fetch_cdec_swe("AAA", 82L, "adjusted", as.Date("2026-10-01"), as.Date("2026-11-25"), 0)
stopifnot(calls == 3L, nrow(saved) == 1L, saved$value == 0,
          saved$obs_date == as.Date("2026-11-24"), saved$sensor_num == 82L)
daily_http <- budget(charToRaw("https://example.invalid/"))
stopifnot(is.null(pt_json_from_url(cdec, "malformed")))
for (status in c(302L, 401L, 403L, 429L, 503L)) {
  headers <- if (status == 503L) charToRaw("rEtRy-AfTeR: 30\r\n") else raw()
  daily_http <- budget(raw(), status, headers)
  refuses(pt_fetch_text(cdec, "refused"), "backoff")
  refuses(daily_http$get(awdb, 1), "backoff")
}

args <- commandArgs(TRUE)
if (length(args)) {
  stopifnot(length(args) == 1L, grepl("^http://127[.]0[.]0[.]1:[0-9]+$", args))
  at <- function(path) snow_daily_http(function(url, handle) {
    curl::curl_fetch_memory(paste0(args, path), handle = handle)
  })
  stopifnot(identical(at("/ok")$get(awdb, 5)$content, charToRaw("[]")))
  stopifnot(at("/error")$get(awdb, 5)$status_code == 500L)
  for (path in c("/redirect", "/backoff")) refuses(at(path)$get(cdec, 5), "backoff")
  for (path in c("/large", "/chunked")) {
    h <- at(path)
    refuses(h$get(awdb, 10), "body cap")
    refuses(h$get(cdec, 1), "body cap")
  }
  message("Native no-redirect, refusal and known/unknown-length size tests passed")
}
message("Daily SWE HTTP accounting and collector integration passed")

# Exercise full-group fallback through the production AWDB URL, parser and meter.
for (name in c("pt_empty_awdb", "build_awdb_data_url", "parse_awdb_data_response", "fetch_awdb_element")) {
  expr <- Filter(function(e) is.call(e) && identical(e[[1L]], quote(`<-`)) &&
                   identical(e[[2L]], as.name(name)), syntax)
  eval(expr[[1L]])
}
test_awdb <- function(statuses, expect_failure = FALSE) {
  calls <- character()
  fixture <- function(url, handle) {
    trips <- utils::URLdecode(sub("^.*stationTriplets=([^&]+).*$", "\\1", url))
    calls <<- c(calls, trips)
    i <- length(calls)
    if (i > length(statuses)) stop("Unplanned fixture GET")
    code <- statuses[[i]]
    content <- if (code != 200L) "gateway" else {
      stations <- strsplit(trips, ",", fixed = TRUE)[[1L]]
      jsonlite::toJSON(lapply(stations, function(t)
        list(stationTriplet = t, data = list(list(values = list(list(date = "2026-11-29", value = 0)))))),
        auto_unbox = TRUE)
    }
    list(status_code = code, headers = charToRaw(paste0("HTTP/1.1 ", code, " Fixture\r\n\r\n")),
         content = charToRaw(content))
  }
  daily_http <<- snow_daily_http(fixture)
  trips <- paste0(1:4, ":CA:SNTL")
  out <- tryCatch(fetch_awdb_element(trips, "SNWD", as.Date("2026-10-01"), as.Date("2026-11-29"),
                                     chunk_size = 2L, pause_sec = 0), error = identity)
  stopifnot(identical(calls, c(rep(paste(trips[1:2], collapse = ","), 3),
                                paste(trips[3:4], collapse = ","), paste(trips[1:2], collapse = ","))))
  if (expect_failure) stopifnot(inherits(out, "error"), grepl("deferred chunk 1 remains unavailable", conditionMessage(out)))
  else stopifnot(identical(out$nrcs_station_triplet, trips), all(out$obs_date == as.Date("2026-11-29")),
                 all(out$value == 0), all(out$element_code == "SNWD"))
}
test_awdb(c(502L, 503L, 502L, 200L, 200L))
test_awdb(c(502L, 503L, 502L, 200L, 503L), expect_failure = TRUE)
# Ordinary station-specific failures retain the original individual fallback.
observed_trips <- character()
daily_http <- snow_daily_http(function(url, handle) {
  trips <- utils::URLdecode(sub("^.*stationTriplets=([^&]+).*$", "\\1", url))
  observed_trips <<- c(observed_trips, trips)
  list(status_code = 200L, headers = charToRaw("HTTP/1.1 200 OK\r\n\r\n"), content = charToRaw("[]"))
})
empty <- fetch_awdb_element(c("1:CA:SNTL","2:CA:SNTL"), "WTEQ", as.Date("2026-10-01"),
                            as.Date("2026-11-29"), chunk_size = 2L, pause_sec = 0)
stopifnot(nrow(empty) == 0L, identical(observed_trips,c("1:CA:SNTL,2:CA:SNTL","1:CA:SNTL","2:CA:SNTL")))

# A directly observed error class helps diagnosis without providing clearance.
observer <- cdec_control()
observer$observe <- function(info, err) stop("unverified response")
failed <- snow_daily_http(function(url, handle) {
  e <- simpleError("private fixture detail")
  class(e) <- c("curl_error_got_nothing", class(e))
  stop(e)
}, observer)
evidence <- capture.output(refuses(failed$get(cdec, 1), "directive is unknown"), type = "message")
stopifnot(any(grepl("result=curl_error_got_nothing header_bytes=0 status=0", evidence)),
          !any(grepl("private fixture detail", evidence)))

# Incomplete headers cannot authorize gateway deferral. A real directive stops
# the current run at the transport boundary before station fallback is considered.
daily_http <- budget(charToRaw("gateway"), 502L, charToRaw("HTTP/1.1 502 Bad Gateway\r\nX: partial"))
stopifnot(is.null(pt_fetch_text(awdb, "partial headers", attempts = 1L, defer_gateway = TRUE)))
daily_http <- budget(raw(), 503L, charToRaw("HTTP/1.1 503 Unavailable\r\nRetry-After: 120\r\n\r\n"))
refuses(pt_fetch_text(awdb, "provider hold", attempts = 1L, defer_gateway = TRUE), "backoff")
refuses(daily_http$get(awdb, 1), "backoff")

# A skipped CDEC phase must not turn an unclassified NRCS response into a successful anchor.
local({
  prior <- Sys.getenv("SWE_CDEC_ACTIVITY", unset = NA_character_)
  on.exit(if (is.na(prior)) Sys.unsetenv("SWE_CDEC_ACTIVITY") else Sys.setenv(SWE_CDEC_ACTIVITY = prior))
  Sys.setenv(SWE_CDEC_ACTIVITY = "skip")
  h <- budget(charToRaw("0"), 200L, raw())
  refuses(h$get(awdb, 1), "NRCS response directive unverified")
  refuses(h$get(awdb, 1), "NRCS response directive unverified")
})

# The real meter reserves both transfers. A receive failure without headers
# leaves the CDEC ticket open and cannot trigger a second transfer or a clear.
local({
  ledger <- list()
  cleared <- 0L
  calls <- 0L
  ctl <- cdec_control()
  ctl$account <- function(msg) ledger[[length(ledger) + 1L]] <<- msg
  ctl$finish <- function() cleared <<- cleared + 1L
  transfer <- function(url, handle) {
    calls <<- calls + 1L
    if (url == awdb) return(list(content = charToRaw("0"), status_code = 200L,
                                 headers = charToRaw("HTTP/1.1 200 OK\r\n\r\n")))
    stop(simpleError("fixture interrupted before headers"))
  }
  meter <- snow_daily_http(transfer, ctl)
  stopifnot(rawToChar(meter$get(awdb, 1)$content) == "0")
  for (i in 1:2) refuses(meter$get(cdec, 1), "directive is unknown")
  meter$finish_cdec()
  stopifnot(meter$interrupted(), cleared == 0L, calls == 2L, length(ledger) == 4L,
            ledger[[4L]]$size == -1L, !ledger[[4L]]$complete_headers)
})
