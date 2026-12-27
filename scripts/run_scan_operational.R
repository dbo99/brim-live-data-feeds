# Production wrapper: no new transport or science; errors never echo raw bodies.
scan_account_refusal <- function(account, plan, retry_503=FALSE) {
  number <- function(x) is.numeric(x)&&!is.object(x)&&length(x)==1L&&is.finite(x)
  if(!is.list(account)||is.object(account))return("ACCOUNT_SHAPE")
  if(!is.null(account$fatal))return("FATAL_PRESENT")
  extra <- isTRUE(retry_503) && identical(account$requests,length(plan)+1L)
  if(!extra && !identical(account$requests,length(plan)))return("REQUEST_COUNT_TYPE")
  if(!is.list(account$receipts)||is.object(account$receipts)||length(account$receipts)!=account$requests)return("RECEIPT_COUNT_TYPE")
  failed <- NULL
  total <- 0
  for(i in seq_along(account$receipts)) {
    x<-account$receipts[[i]]
    if(!is.list(x)||is.object(x))return("RECEIPT_SHAPE")
    if(!identical(x$state,"COMPLETE"))return("RECEIPT_STATE")
    if(retry_503 && !isTRUE(x$headers_verified))return("RECEIPT_STATE")
    if(!number(x$status))return("RECEIPT_STATUS")
    if(x$status!=200) {
      if(!extra || i <= 2L || i > length(plan) || x$status!=503 || !is.null(failed))return("RECEIPT_STATUS")
      failed <- plan[[i]]
    }
    if(!number(x$attempt)||x$attempt!=i)return("RECEIPT_ATTEMPT")
    if(!identical(x$method,if(i==1)"GET" else "POST"))return("RECEIPT_METHOD")
    expected <- if(i<=length(plan)) plan[[i]] else failed
    if(is.null(expected)||!identical(x$request_key,expected))return("RECEIPT_IDENTITY")
    if(!number(x$body_bytes)||x$body_bytes!=floor(x$body_bytes)||x$body_bytes<0||x$body_bytes>2097152)return("RECEIPT_BYTES")
    if(retry_503) {
      limit <- min(2097151,182452223-total)
      if(!number(x$body_allowance_reserved)||x$body_allowance_reserved!=limit||x$body_bytes>limit)return("RECEIPT_BYTES")
      total <- total+x$body_bytes
    }
    if(!number(x$timeout_seconds))return("TIMEOUT_NONFINITE_TYPE")
    if(x$timeout_seconds<=0||x$timeout_seconds>20)return("TIMEOUT_LIMIT")
  }
  if(!number(account$body_bytes)||account$body_bytes<0||account$body_bytes>182452224)return("TOTAL_BYTES")
  if(sum(vapply(account$receipts,function(x)x$body_bytes,numeric(1)))!=account$body_bytes)return("BYTE_SUM")
  "NONE"
}
scan_account_complete <- function(account, plan) identical(scan_account_refusal(account, plan),"NONE")
# Only fixed labels and numeric accounting cross the public receipt boundary.
# Neither conditionMessage() nor an arbitrary condition class is exported.
scan_error_label <- function(e) {
  if(is.null(e))return("NONE")
  if(inherits(e,"scan_fatal"))return("SCAN_FATAL")
  if(inherits(e,"simpleError"))return("SIMPLE_ERROR")
  "OTHER_ERROR"
}
scan_public_account <- function(a) {
  if(!is.list(a)||is.object(a))return(NULL)
  number <- function(x) if(is.numeric(x)&&!is.object(x)&&length(x)==1L&&is.finite(x))unname(as.numeric(x)) else NULL
  label <- function(x,allowed) if(is.character(x)&&!is.object(x)&&length(x)==1L&&!is.na(x)&&x %in% allowed)unname(as.character(x)) else "UNRECOGNIZED"
  if(!is.list(a$receipts)||is.object(a$receipts)||length(a$receipts)>87L)return(NULL)
  list(requests=number(a$requests),body_bytes=number(a$body_bytes),
       fatal=if(is.null(a$fatal))NULL else "PRESENT",
       receipts=unname(lapply(a$receipts,function(x){if(!is.list(x)||is.object(x))return(NULL);c(
         if(!is.null(x$headers_verified))list(headers_verified=isTRUE(x$headers_verified)),
         list(request_key=if(is.character(x$request_key) && !is.object(x$request_key) &&
           length(x$request_key)==1L && !is.na(x$request_key) &&
           grepl("^(GET|[0-9]{1,8}/[0-9]{4})$",x$request_key)) unname(x$request_key) else NULL,
         attempt=number(x$attempt),method=label(x$method,c("GET","POST")),
         state=label(x$state,c("COMPLETE","UNKNOWN")),status=number(x$status),
         body_bytes=number(x$body_bytes),body_allowance_reserved=number(x$body_allowance_reserved),
         timeout_seconds=number(x$timeout_seconds)))})))
}
scan_write_receipt <- function(value,path) {
  # JSON is not a bit/type-preserving record. The fixed refusal code is
  # computed on the original R operands before this serialization boundary.
  pending <- tempfile("scan-receipt-",tmpdir=dirname(path))
  jsonlite::write_json(value,pending,auto_unbox=TRUE,null="null",digits=NA)
  stopifnot(file.rename(pending,path))
}
scan_run <- function(builder,admit,path,retry_503=FALSE) {
  scope <- new.env(parent=globalenv())
  phase <- "RUNTIME_ADMISSION";builder_state <- "NOT_RUN";predicate <- NULL;refusal <- "NOT_EVALUATED"
  outcome <- "RUNTIME_RECEIPT_FAILURE";failure <- NULL;account <- NULL
  failure <- tryCatch({
    plan <- admit()
    stopifnot(is.character(plan), length(plan) > 1L, length(plan) <= 87L,
              identical(plan[[1]], "GET"), !anyDuplicated(plan),
              all(grepl("^[0-9]{1,8}/[0-9]{4}$", plan[-1])))
    previous <- options(brim.scan.request_plan=plan, brim.scan.retry_503=retry_503)
    on.exit(options(previous), add=TRUE)
    phase <- "BUILDER"
    builder_failure <- tryCatch({builder(scope);NULL},error=identity)
    builder_state <- if(is.null(builder_failure))"RETURNED" else "EXCEPTION"
    phase <- "ACCOUNT_SNAPSHOT"
    account <- tryCatch(if(exists("pt_scan_http",scope,inherits=FALSE))scope$pt_scan_http$snapshot() else NULL,
      error=function(e){refusal<<-"SNAPSHOT_EXCEPTION";stop(e)})
    phase <- "ACCOUNT_PREDICATE"
    predicate_failure <- NULL
    predicate <- tryCatch({refusal<-scan_account_refusal(account, plan, retry_503);identical(refusal,"NONE")},
      error=function(e){predicate_failure<<-e;refusal<<-"PREDICATE_EXCEPTION";FALSE})
    if(!is.null(builder_failure)) {
      outcome <- "BUILDER_EXCEPTION";phase <- "BUILDER";builder_failure
    } else if(!predicate) {
      outcome <- "ACCOUNT_REJECTED";predicate_failure
    } else {outcome <- "BUILT_ACCOUNT_COMPLETE";phase <- "COMPLETE";NULL}
  },error=identity)
  # A snapshot/serialization failure never hides a completed builder exception
  # marker or creates a successful account. Missing receipt is also diagnosed
  # independently by the workflow finalizer.
  receipt_error <- tryCatch({
    public_id <- function(name,pattern){x<-Sys.getenv(name);if(grepl(pattern,x))x else NULL}
    receipt <- list(status=outcome,phase=phase,builder_state=builder_state,
      source_sha=public_id("GITHUB_SHA","^[0-9a-f]{40}$"),
      run_id=public_id("GITHUB_RUN_ID","^[1-9][0-9]{0,19}$"),
      run_attempt=public_id("GITHUB_RUN_ATTEMPT","^[1-9][0-9]{0,3}$"),
      exception_class=scan_error_label(failure),account_predicate=predicate,account_refusal=refusal,
      account=scan_public_account(account),raw_provider_errors_disclosed=FALSE)
    if(!is.null(receipt$account$fatal)) {
      # Only the meter knows which stop it latched. An error message or
      # a configured timeout cannot establish a transport cause.
      reasons <- c(scan_backend_error="BACKEND_EXCEPTION", scan_deadline_exceeded="DEADLINE",
                   scan_budget_exhausted="BUDGET", scan_provider_refusal="PROVIDER_STOP",
                   scan_accounting_error="ACCOUNTING", scan_integrity_error="INTEGRITY")
      receipt$fatal_reason <- if(is.character(account$fatal) && !is.object(account$fatal) &&
        length(account$fatal)==1L && account$fatal %in% names(reasons)) reasons[[account$fatal]] else "UNKNOWN"
    }
    scan_write_receipt(receipt,path);NULL
  },error=identity)
  if(!is.null(receipt_error)) {
    outcome <- "RUNTIME_RECEIPT_FAILURE"
    # A filesystem refusal may also prevent this minimal fallback. Emit only
    # the fixed failure label; the independent finalizer must not assume write.
    tryCatch(scan_write_receipt(list(status=outcome,phase="RECEIPT_WRITE",
      builder_state=builder_state,exception_class=scan_error_label(receipt_error),
      account_predicate=NULL,account_refusal="RECEIPT_EXCEPTION",account=NULL,raw_provider_errors_disclosed=FALSE),path),error=function(e)NULL)
  }
  cat("SCAN wrapper ",outcome,"\n",sep="")
  if(identical(outcome,"BUILT_ACCOUNT_COMPLETE"))0L else 1L
}
# The guard writes the opt-in only after both admissions. Verify that
# reservation against the exact standing bytes before calling the builder.
scan_repeat_authorized <- function(control, reservation) {
  if (!"station_503_retry" %in% names(reservation)) return(FALSE)
  raw <- Sys.getenv("SCAN_DAILY_PILOT_JSON")
  grant <- jsonlite::parse_json(raw)
  approval <- jsonlite::fromJSON(file.path(control,"approval-pre-acquisition.json"))
  digest <- tools::sha256sum(bytes=charToRaw(raw))
  stopifnot(identical(reservation$station_503_retry, "after-grid-v1"),
            identical(grant$station_503_retry, reservation$station_503_retry),
            identical(grant$schema, "scan-standing-3"), identical(grant$kind, "standing"),
            isTRUE(grant$approved), identical(grant$acquire_only, FALSE),
            identical(approval$status, "ADMITTED"), identical(approval$policy_sha256, digest),
            identical(approval$source_sha, Sys.getenv("GITHUB_SHA")),
            identical(approval$run_id, Sys.getenv("GITHUB_RUN_ID")),
            identical(approval$run_attempt, "1"), Sys.getenv("GITHUB_RUN_ATTEMPT") == "1",
            identical(approval$source_cutoff_date, reservation$source_cutoff_date),
            Sys.getenv("SCAN_NRCS_CLEARANCE") == paste0("schedule/standing/", digest),
            Sys.getenv("SCAN_PROVIDER_HOLD") == "false",
            Sys.getenv("SCAN_FETCH_RETRIES") == "1", Sys.getenv("SCAN_NWCC_PREFLIGHT_RETRIES") == "1")
  TRUE
}

scan_main <- function() {
  control <- file.path(Sys.getenv("RUNNER_TEMP"),"scan-control")
  reservation <- jsonlite::fromJSON(file.path(control,"campaign-reservation.json"))
  admit <- function() {
    required <- c(soilDB="2.9.2", httr="1.4.9", curl="8.1.0")
    stopifnot(getRversion()=="4.6.1",all(vapply(names(required),function(n)as.character(packageVersion(n)),character(1))==required))
    stopifnot(reservation$state=="UNKNOWN_RESERVED_BEFORE_LAUNCH",as.character(reservation$run_id)==Sys.getenv("GITHUB_RUN_ID"),reservation$attempt==1)
    deadline <- as.POSIXct(Sys.getenv("SCAN_RUN_DEADLINE_UTC"),format="%Y-%m-%dT%H:%M:%SZ",tz="UTC")
    stopifnot(is.finite(as.numeric(deadline)),as.numeric(difftime(deadline,Sys.time(),units="secs"))>1230)
    stopifnot(identical(reservation$source_cutoff_date, Sys.getenv("SCAN_SOURCE_CUTOFF_DATE")))
    reservation$request_plan
  }
  scan_run(function(scope)source(file.path(Sys.getenv("GITHUB_WORKSPACE"),"scripts/build_scan_soil_moisture_latest.R"),local=scope),
           admit,file.path(control,"runtime-account.json"),scan_repeat_authorized(control, reservation))
}
if(sys.nframe()==0L)quit(status=scan_main())
