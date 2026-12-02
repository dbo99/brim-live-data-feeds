# Network-denied fixtures for the unchanged call sites and actual candidate functions.
args <- commandArgs(TRUE)
scenario <- args[1L]
trace <- args[2L]
source("scripts/cdec_control.R")
source("scripts/snow_pillow_daily_http.R")
load_functions <- function(path, names) {
  code <- as.list(parse(path))
  for (name in names) {
    matches <- Filter(function(e) is.call(e) && identical(e[[1]], quote(`<-`)) &&
                        identical(e[[2]], as.name(name)), code)
    stopifnot(length(matches) == 1L)
    eval(matches[[1L]], .GlobalEnv)
  }
}
load_functions("scripts/build_cdec_reservoir_latest.R", c("pt_force_utf8", "pt_fetch_text"))
reservoir_fetch <- pt_fetch_text
load_functions("scripts/build_snow_pillow_latest.R",
               c("pt_chr", "pt_date", "pt_num", "pt_empty_cdec", "first_existing_col",
                 "pt_fetch_text", "pt_json_from_url", "pt_parse_cdec_json_response", "fetch_cdec_swe"))
PT_FETCH_ATTEMPTS <- 3L
PT_FETCH_TIMEOUT_SEC <- 90L
CDEC_DAILY_INTERVAL <- "D"
LOCAL_TZ <- "America/Los_Angeles"
Sys.sleep <- function(...) invisible(NULL) # eliminate fixture delays only
count <- 0L
resp <- function(status, body, fields = character()) {
  lines <- c(paste("HTTP/1.1", status, "fixture"), fields, "", "")
  list(status_code = status, content = charToRaw(body), headers = charToRaw(paste(lines, collapse = "\r\n")))
}
transfer <- function(url, handle) {
  count <<- count+1L
  cat(url, "\n", sep = "", file = trace, append = TRUE)
  if (scenario == "reservoir-wait" && count == 1L) {
    barrier <- Sys.getenv("CDEC_FIXTURE_WAIT")
    file.create(paste0(barrier, ".entered"))
    end <- Sys.time() + 12
    while (!file.exists(barrier) && Sys.time() < end) base::Sys.sleep(0.02)
    stopifnot(file.exists(barrier))
  }
  socket <- Sys.getenv("CDEC_TEST_SOCKET")
  if (nzchar(socket)) {
    curl::handle_setopt(handle, unix_socket_path = socket, proxy = "")
    return(curl::curl_fetch_memory(sub("^https://", "http://", url), handle = handle))
  }
  if (scenario == "crash-zero") quit(save="no",status=0)
  if (scenario == "crash") quit(save = "no", status = 75)
  if (scenario == "timeout") stop("unclassified transport interruption")
  if (scenario == "resolve" && count == 1L) {
    e <- simpleError("fixture DNS failure")
    class(e) <- c("curl_error_couldnt_resolve_host", class(e))
    stop(e)
  }
  if (scenario == "partial" && count == 1L)
    return(list(status_code=200L, content=raw(), headers=charToRaw("HTTP/1.1 200 OK\r\nRetry-After:")))
  if (scenario == "swe-data")
    return(switch(as.character(count), "1"=resp(500L,"error"), "2"=resp(200L,"[]"),
                  resp(200L,'[{"stationId":"AAA","date":"2026-11-24","value":0}]')))
  if (scenario == "swe-refuse") return(resp(429L, "body", "Retry-After: 60"))
  if (scenario == "swe-until") return(resp(503L, "body", "Retry-After: Tue, 01 Dec 2026 16:00:00 GMT"))
  if (scenario == "swe-redirect") return(resp(302L, "body", "Location: /skip"))
  if (scenario == "reservoir-duplicate") return(resp(503L, "body", c("Retry-After: 5","RETRY-AFTER: 20")))
  if (scenario == "reservoir-429") return(resp(429L,"looks like a valid reservoir report"))
  if (scenario == "redirect-hold" && count == 1L)
    return(resp(302L,"body", c("Retry-After: 30", "Location: /do-not-contact")))
  if (scenario %in% c("redirect-hop-hold", "redirect-clean") && count == 1L)
    return(resp(302L,"", "Location: ../reportapp/javareports?name=RES"))
  if (scenario == "redirect-hop-hold" && count == 2L)
    return(resp(429L,"html", "Retry-After: 10"))
  if (scenario == "foreign-hold" && count == 2L) return(resp(429L,"html","Retry-After: 30"))
  if (scenario %in% c("redirect-foreign","foreign-hold") && count == 1L) return(resp(302L,"", "Location: https://example.invalid/report"))
  if (scenario == "external-to-covered" && count == 1L)
    return(resp(302L,"", "Location: https://CDEC.water.ca.gov.:443/reportapp/javareports"))
  if (scenario == "all-empty") return(resp(200L,""))
  if (scenario == "reservoir-empty" && count == 1L) return(resp(200L, ""))
  resp(200L, "0")
}
base <- "https://cdec.water.ca.gov"
cdec <- paste0(base, "/dynamicapp/req/JSONDataServlet?fixture")
nrcs <- "https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data?fixture"
read_result <- function() {
  if (startsWith(scenario, "swe-")) {
    daily_http <<- snow_daily_http(transfer)
    if (scenario == "swe-data") {
      d <- fetch_cdec_swe("AAA", 82L, "adjusted", as.Date("2026-10-01"), as.Date("2026-11-25"), 0)
      stopifnot(count == 3L, nrow(d) == 1L, d$value == 0, d$obs_date == as.Date("2026-11-24"), d$sensor_num == 82L)
    } else if (scenario == "swe-budget") {
      for (i in seq_len(32L)) daily_http$get(nrcs, 2)
      stopifnot(inherits(tryCatch(daily_http$get(nrcs, 2), error=identity), "snow_provider_cap"))
      for (i in seq_len(288L)) daily_http$get(cdec, 2)
      stopifnot(inherits(tryCatch(daily_http$get(cdec, 2), error=identity), "snow_provider_cap"))
    } else if (scenario == "swe-nrcs") {
      stopifnot(rawToChar(daily_http$get(nrcs, 2)$content) == "0")
    } else {
      stopifnot(rawToChar(daily_http$get(cdec, 2)$content) == "0")
    }
    daily_http$finish_cdec()
    return()
  }
  reservoir_cdec <<- cdec_control()
  if (scenario %in% c("external-to-covered", "external")) {
    reservoir_fetch("https://example.invalid/start", retries=2, transfer=transfer)
    return()
  }
  for (route in c("/dynamicapp/getAll", "/reportapp/javareports")) {
    txt <- reservoir_fetch(paste0(base,route), retries=3L, route=route, transfer=transfer)
    stopifnot(identical(txt, "0"))
  }
  reservoir_cdec$finish()
}
read_result()
