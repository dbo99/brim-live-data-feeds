source(file.path(Sys.getenv("GITHUB_WORKSPACE", unset = "."), "scripts", "cdec_control.R"), local = TRUE)

# Serial GETs, one fresh HTTP/1.1 connection per attempt. The native size
# limit also applies to transfers without a known Content-Length (curl 8.4+).
snow_daily_http <- function(transfer = curl::curl_fetch_memory, control = cdec_control()) {
  if (numeric_version(curl::curl_version()$version) < "8.4.0")
    stop("SWE requires libcurl 8.4+ for streaming size limits")
  attempts <- c(NRCS = 0L, CDEC = 0L)
  limits <- c(NRCS = 32L, CDEC = 288L)
  charged <- 0
  held <- NULL
  cdec_interrupted <- FALSE
  refuse_interrupted_cdec <- function() {
    err <- simpleError("CDEC response directive is unknown")
    class(err) <- c("snow_cdec_interrupted", class(err))
    stop(err)
  }
  stop_run <- function(reason) {
    held <<- reason
    control$finish()
    stop(reason, call. = FALSE)
  }
  check <- function() {
    if (!is.null(held)) stop(held, call. = FALSE)
    control$check()
  }
  get <- function(url, timeout) {
    check()
    provider <- if (startsWith(url, "https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data?")) {
      "NRCS"
    } else if (startsWith(url, "https://cdec.water.ca.gov/dynamicapp/req/JSONDataServlet?")) {
      "CDEC"
    } else stop_run("Unapproved SWE endpoint")
    if (provider == "CDEC" && cdec_interrupted) refuse_interrupted_cdec()
    if (attempts[[provider]] >= limits[[provider]]) {
      error <- simpleError(paste(provider, "attempt cap"))
      class(error) <- c("snow_provider_cap", class(error))
      stop(error)
    }
    allowance <- min(4 * 1024^2, 64 * 1024^2 - charged)
    if (allowance <= 0) stop_run("SWE aggregate body cap")
    handle <- curl::new_handle(followlocation = FALSE, maxredirs = 0L, proxy = "",
                               http_version = 2L, fresh_connect = TRUE, forbid_reuse = TRUE,
                               accept_encoding = "identity", http_content_decoding = FALSE,
                               maxfilesize = allowance, timeout = timeout, connecttimeout = min(30, timeout),
                               useragent = "BRIM-snow-pillow-latest/1.0")
    # Charge before I/O. Release unused bytes only for a complete measured response.
    if (provider == "CDEC") control$begin("/dynamicapp/req/JSONDataServlet")
    control$account(list(op = "reserve", provider = provider))
    attempts[[provider]] <<- attempts[[provider]] + 1L
    charged <<- charged + allowance
    message("SWE_HTTP reserve ", provider, " attempt=", attempts[[provider]],
            " body_allowance=", allowance, " cumulative_reserved=", charged)
    measured <- NA_integer_
    status <- NA_integer_
    on.exit(message("SWE_HTTP ", provider, " attempts=", attempts[[provider]],
                    " status=", status, " body_bytes=", measured, " cumulative_charge=", charged))
    resp <- tryCatch(transfer(url, handle = handle), error = identity)
    info <- if (inherits(resp, "error")) curl::handle_data(handle) else resp
    status <- info$status_code
    if (!inherits(resp, "error")) {
      measured <- length(resp$content)
      if (measured <= allowance) charged <<- charged - (allowance - measured)
    }
    # Send bounded measurements before control classification can stop the child.
    kind <- "ok"
    if (inherits(resp, "error")) {
      classes <- intersect(class(resp), c("curl_error_couldnt_resolve_host",
                            "curl_error_couldnt_connect", "curl_error_operation_timedout",
                            "curl_error_filesize_exceeded"))
      kind <- if (length(classes)) classes[[1L]] else "transport_error"
    }
    fields <- tryCatch(cdec_http_fields(info$headers, status), error = function(e) NULL)
    retry <- if (is.null(fields)) character() else fields$retry_after
    control$account(list(op = "measurement", code = if (length(status) == 1L && !is.na(status)) as.integer(status) else 0L,
                         size = if (is.na(measured)) -1L else measured, kind = kind,
                         complete_headers = !is.null(fields), retry = I(unname(retry))))
    if (provider == "NRCS" && identical(Sys.getenv("SWE_CDEC_ACTIVITY"), "skip") &&
        is.null(fields)) stop_run("NRCS response directive unverified during single-provider acquisition")
    if (provider == "CDEC") {
      if (is.null(fields)) {
        # Retain a fixed diagnostic before observe() can stop the child. Do not
        # emit error text, headers or URLs, or infer a disposition from the class.
        known <- c("curl_error_got_nothing", "curl_error_recv_error", "curl_error_send_error",
                   "curl_error_partial_file", "curl_error_ssl_connect_error",
                   "curl_error_couldnt_connect", "curl_error_couldnt_resolve_host",
                   "curl_error_operation_timedout", "curl_error_filesize_exceeded")
        matched <- intersect(class(resp), known)
        cause <- if (length(matched)) matched[[1L]] else if (inherits(resp, "error")) "other_error" else "returned_response"
        message("SWE CDEC unverified headers: result=", cause,
                " header_bytes=", length(info$headers), " status=", status)
      }
      # The measurement has already been acknowledged. Keep this exact open
      # ticket and its conservative byte charge for the failed-acquisition ledger.
      if (is.null(fields) && identical(as.integer(status), 0L) && is.na(measured) &&
          !kind %in% c("ok", "curl_error_couldnt_connect", "curl_error_couldnt_resolve_host",
                        "curl_error_filesize_exceeded")) {
        cdec_interrupted <<- TRUE
        refuse_interrupted_cdec()
      }
      control$observe(info, if (inherits(resp, "error")) resp)
    }
    if (!is.na(measured) && measured > allowance) stop_run("Native SWE response exceeded its bound")
    if (inherits(resp, "curl_error_filesize_exceeded")) stop_run("SWE response or aggregate body cap")
    headers <- rawToChar(info$headers)
    if (status %in% c(401L, 403L, 429L) || (status >= 300L && status < 400L) ||
        grepl("(?im)^retry-after[[:blank:]]*:", headers, perl = TRUE))
      stop_run(paste(provider, "redirect, refusal or provider backoff"))
    if (inherits(resp, "error")) stop(resp)
    if (provider == "NRCS") resp$verified_gateway <- status %in% c(502L, 503L) && !is.null(fields) && !length(retry)
    resp
  }
  list(get = get, check = check, interrupted = function() cdec_interrupted,
       finish_cdec = function() if (!cdec_interrupted) control$finish())
}
