# Run from the checkout root with soilDB 2.9.2. The in-process backend supplies
# all response bytes; source, installed request construction and parser are real.
root <- normalizePath(".")
source("scripts/run_scan_operational.R")
stopifnot(as.character(packageVersion("soilDB")) == "2.9.2")
Sys.setenv(GITHUB_WORKSPACE=root, SCAN_HTTP_MAX_REQUESTS="87", SCAN_HTTP_RESPONSE_BYTES="2097151",
           SCAN_HTTP_TOTAL_BYTES="182452223", SCAN_HTTP_CAMPAIGN_SECONDS="1200",
           SCAN_FETCH_TIMEOUT_SEC="20", SCAN_NWCC_PREFLIGHT_TIMEOUT_SEC="20",
           SCAN_NWCC_PREFLIGHT_RETRIES="1", SCAN_FETCH_RETRIES="1", SCAN_SMS_REQUEST_PAUSE_SEC="0",
           SCAN_CANARY_SITE_CODES="2218", SCAN_CANARY_MAX_REQUESTS="1", SCAN_CANARY_MIN_SUCCESSES="1",
           SCAN_STATION_INDEX_CSV=file.path(root, "data/input/scan_station_index.csv"),
           SCAN_SMS_PERCENTILES_CSV=file.path(root, "data/input/scan_sms_waterday_percentiles.csv"),
           SCAN_DEPTH_STYLE_CSV=file.path(root, "data/input/scan_depth_style.csv"))

fixture_backend <- function(method, url, form, timeout, read_limit, consume, check) {
  text <- "OK"
  if (method == "POST") {
    stopifnot(as.character(form$report) == "SMS", as.character(form$timeseries) == "Daily")
    dates <- if (form$year == 2026) c("2026-10-01","2026-12-30","2026-12-31") else "2027-01-01"
    text <- paste(c("Site Id,Date,Time,SMS.I-1:-2 (pct),SMS.I-1:-8 (pct),",
                    paste0(form$sitenum, ",", dates, ",,0,25,"),
                    paste0(form$sitenum, ",", form$year, "-11-01,,-99.9,-99.9,")), collapse="\n")
  }
  consume(charToRaw(text))
  list(status=200L, headers=charToRaw("HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n\r\n"), complete=TRUE)
}
options(brim.scan.http.backend=fixture_backend)
work <- tempfile("scan-calendar-")
dir.create(work)
for (day in c("2026-12-31", "2027-01-01", "2027-01-02")) {
  Sys.unsetenv(c("SCAN_DAILY_PILOT_JSON", "SCAN_NRCS_CLEARANCE"))
  setwd(root)
  cutoff <- as.character(as.Date(day) - 1L)
  Sys.setenv(SCAN_SOURCE_CUTOFF_DATE=cutoff)
  generate <- paste("from pathlib import Path; import sys; sys.path.insert(0,'scripts');",
                    "from scan_operational_guard import request_plan;",
                    "print(*request_plan(Path.cwd(), sys.argv[1]), sep='\\n')")
  plan <- system2("python3", c("-B", "-c", shQuote(generate), cutoff), stdout=TRUE)
  count <- if (day == "2027-01-02") 57L else 29L
  stopifnot(length(plan) == count)
  dest <- file.path(work, day)
  artifact <- file.path(dest, "artifact")
  control <- file.path(dest, "scan-control")
  candidate <- file.path(artifact, "candidate")
  dir.create(candidate, recursive=TRUE)
  dir.create(control)
  account <- file.path(control, "runtime-account.json")
  reservation <- list(state="UNKNOWN_RESERVED_BEFORE_LAUNCH", source_cutoff_date=cutoff, request_plan=plan)
  jsonlite::write_json(reservation, file.path(control, "campaign-reservation.json"), auto_unbox=TRUE)
  setwd(candidate)
  builder <- function(scope) {
    scope$Sys.time <- function() as.POSIXct(paste(day, "20:00:00"), tz="UTC")
    source(file.path(root, "scripts/build_scan_soil_moisture_latest.R"), local=scope)
  }
  stopifnot(scan_run(builder, function() plan, account) == 0L)
  receipt <- jsonlite::fromJSON(account)
  stopifnot(identical(receipt$account$receipts$request_key, plan),
            identical(receipt$account$requests, count))
  trace <- read.csv("docs/data/scan_soil_moisture_current_wy_trace.csv")
  stopifnot(length(unique(trace$site_code)) == 28, setequal(unique(trace$depth_in), c(2,8)),
            all(trace$sms_pct[trace$depth_in == 2] == 0), all(trace$sms_pct[trace$depth_in == 8] == 25),
            !"2026-11-01" %in% trace$obs_date, min(trace$obs_date) == "2026-10-01",
            max(trace$obs_date) == cutoff)
  validator <- file.path(root, "scripts/scan_soil_moisture_publisher.py")
  stopifnot(system2("python3", c("-B", shQuote(validator), "validate", "--root", ".")) == 0L)
  files <- list.files("docs/data", full.names=TRUE)
  summary <- jsonlite::fromJSON("docs/data/scan_soil_moisture_latest_summary.json")
  paths <- c("scan_soil_moisture_latest.geojson", "scan_soil_moisture_latest_summary.json",
             "scan_soil_moisture_current_wy_trace.csv", "scan_soil_moisture_current_wy_trace_summary.json",
             "scan_depth_style.csv")
  allowlist <- as.vector(rbind("--allowlist", file.path("docs/data", paths)))
  prepare <- c("-B", file.path(root, "scripts/main_publisher.py"), "prepare", "--candidate-root", candidate,
               "--output", file.path(artifact, "candidate-metadata.json"), "--product-id", "scan-soil-moisture-latest",
               "--semantic-key-type", "feed_build_time_utc", "--semantic-key", summary$feed_build_time_utc,
               "--source-event-sha", strrep("a",40), allowlist)
  stopifnot(system2("python3", shQuote(prepare)) == 0L)
  audit <- c("-B", file.path(root, "scripts/run_scan_operational.py"), "audit-candidate", artifact, account)
  stopifnot(system2("python3", shQuote(audit)) == 0L)
  hashes <- tools::md5sum(files)
  stopifnot(length(files) == 5L)
  # Repeat against the saved outputs with an unreconciled second transfer.
  options(brim.scan.http.backend=function(method, ...) {
    if (method == "POST") stop("synthetic interrupted transfer")
    fixture_backend(method, ...)
  })
  stopifnot(scan_run(builder, function() plan, account) == 1L)
  failed <- jsonlite::fromJSON(account)
  stopifnot(identical(failed$account$receipts$state, c("COMPLETE","UNKNOWN")),
            !failed$account_predicate, identical(hashes, tools::md5sum(files)))
  stopifnot(system2("python3", shQuote(audit)) != 0L)
  options(brim.scan.http.backend=fixture_backend)
  # Exercise the same form, parser, builder, R account, Python audit and
  # product validator. No hosted runtime or provider is being simulated as real.
  if (day != "2026-12-31") {
    target <- "2144/2026"
    other <- tail(setdiff(plan,target),1)
    grant <- '{"kind":"standing","approved":true,"schema":"scan-standing-3","acquire_only":false,"station_503_retry":"after-grid-v1"}'
    digest <- tools::sha256sum(bytes=charToRaw(grant))
    Sys.setenv(SCAN_CHILD_DEADLINE_EPOCH=as.character(floor(as.numeric(Sys.time()))+1170),
               SCAN_DAILY_PILOT_JSON=grant, SCAN_PROVIDER_HOLD="false", GITHUB_RUN_ID="123",
               GITHUB_RUN_ATTEMPT="1", GITHUB_EVENT_NAME="schedule", GITHUB_SHA=strrep("a",40),
               SCAN_NRCS_CLEARANCE=paste0("schedule/standing/",digest))
    approval <- list(status="ADMITTED", policy_sha256=digest, source_sha=strrep("a",40),
                     run_id="123", run_attempt="1", source_cutoff_date=cutoff)
    jsonlite::write_json(approval,file.path(control,"approval-pre-acquisition.json"),auto_unbox=TRUE)
    stopifnot(!scan_repeat_authorized(control,reservation))
    reservation <- c(reservation,list(station_503_retry="after-grid-v1",run_id=123,attempt=1,
                                     maximum_requests=87,maximum_decoded_bytes=182452224))
    jsonlite::write_json(reservation,file.path(control,"campaign-reservation.json"),auto_unbox=TRUE)
    for (bad in list(list(SCAN_PROVIDER_HOLD="true"),list(SCAN_NRCS_CLEARANCE="wrong"),
                     list(SCAN_DAILY_PILOT_JSON="{}"),list(GITHUB_RUN_ATTEMPT="2"))) {
      previous <- as.list(Sys.getenv(names(bad),names=TRUE))
      do.call(Sys.setenv,bad)
      stopifnot(inherits(try(scan_repeat_authorized(control,reservation),silent=TRUE),"try-error"))
      do.call(Sys.setenv,previous)
    }
    for (mode in if (count==29L) c("twice","peer","invalid","lost","recover") else "recover") {
      seen <- character()
      seen_forms <- list()
      options(brim.scan.http.backend=function(method,url,form,timeout,read_limit,consume,check) {
        key <- if(method=="GET") "GET" else paste(form$sitenum,form$year,sep="/")
        seen <<- c(seen,key)
        if (key==target) seen_forms[[length(seen_forms)+1L]] <<- form
        if ((key==target && (length(seen_forms)==1L || mode=="twice")) ||
            (mode=="peer" && key==other)) {
          consume(charToRaw(strrep("x",299)))
          return(list(status=503L,headers=charToRaw("HTTP/1.1 503 Busy\r\nContent-Length: 299\r\n\r\n"), complete=TRUE))
        }
        if (length(seen)>count && mode=="lost") stop("interrupted response")
        if (length(seen)>count && mode=="invalid") {
          consume(charToRaw("<html>wrong body</html>"))
          return(list(status=200L,headers=charToRaw("HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n"),complete=TRUE))
        }
        fixture_backend(method,url,form,timeout,read_limit,consume,check)
      })
      rc <- scan_run(builder,function() plan,account,scan_repeat_authorized(control,reservation))
      result <- jsonlite::fromJSON(account)
      rows <- result$account$receipts
      wanted <- if(mode=="peer") plan else c(plan,target)
      stopifnot(identical(seen,wanted),identical(rows$request_key,wanted),
                identical(rows$attempt,seq_along(wanted)),result$account$requests==length(wanted),
                result$account$body_bytes==sum(rows$body_bytes),
                rows$status[match(target,plan)]==503L,rows$body_bytes[match(target,plan)]==299L,
                identical(hashes,tools::md5sum(files)))
      if(mode!="peer")stopifnot(identical(seen_forms[[1]],seen_forms[[2]]))
      if(mode=="recover") {
        stopifnot(rc==0L,all(rows$headers_verified),tail(rows$status,1)==200,
                  result$account$body_bytes==receipt$account$body_bytes+299,
                  system2("python3",c("-B",shQuote(validator),"validate","--root","."))==0L,
                  system2("python3",shQuote(prepare))==0L,
                  system2("python3",shQuote(audit))==0L)
      } else {
        stopifnot(rc==1L,!result$account_predicate,system2("python3",shQuote(audit))!=0L)
        if(mode %in% c("twice","peer"))stopifnot(result$account_refusal=="RECEIPT_STATUS",
                 sum(rows$status==503)==2L, result$exception_class=="SIMPLE_ERROR")
        if(mode=="lost")stopifnot(tail(rows$state,1)=="UNKNOWN",result$account$fatal=="PRESENT")
        if(mode=="invalid")stopifnot(tail(rows$status,1)==200,result$account$fatal=="PRESENT")
      }
      check <- paste("import sys; sys.path[:0]=[sys.argv[1]+'/scripts',sys.argv[1]+'/tests/soil_moisture'];",
                     "from test_scan_failure_recording import check_grid_finalizer;",
                     "check_grid_finalizer(sys.argv[2],sys.argv[3])")
      stopifnot(system2("python3",shQuote(c("-B","-c",check,root,control,mode)))==0L)
      cat("PASS post-grid",mode,day,length(seen),result$account$body_bytes,result$status,"\n")
    }
    options(brim.scan.http.backend=fixture_backend)
  }
  cat("PASS operating day", day, "cutoff", cutoff, "requests", count, "last-good files", length(files), "\n")
}
setwd(root)
