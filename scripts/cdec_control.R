# The collector exchanges bounded control messages only. Git credentials and
# owner identity belong to its trusted supervisor. Open pipes only at CDEC entry.
cdec_control <- function() {
  tx <- rx <- NULL
  blocked <- NULL
  started <- FALSE
  completed <- FALSE
  refuse <- function(reason = "CDEC control unresolved or provider hold") {
    if (is.null(blocked)) {
      blocked <<- reason
      message(reason)
    }
    stop(blocked, call. = FALSE)
  }
  check <- function() if (!is.null(blocked)) refuse()
  send <- function(request) {
    check()
    if (completed) refuse()
    reply <- tryCatch({
      if (is.null(tx)) {
        dir <- Sys.getenv("BRIM_CDEC_CONTROL_DIR")
        if (!nzchar(dir)) refuse()
        tx <<- fifo(file.path(dir, "request"), "w", blocking = TRUE)
        rx <<- fifo(file.path(dir, "reply"), "r", blocking = TRUE)
      }
      line <- jsonlite::toJSON(request, auto_unbox = TRUE)
      if (nchar(line, type = "bytes") > 8191L) refuse()
      writeLines(line, tx)
      flush(tx)
      readLines(rx, n = 1L, warn = FALSE)
    }, error = function(e) character())
    if (!identical(reply, "OK")) {
      reason <- if (identical(reply, "HOLD")) "supervisor refused" else "acknowledgement missing"
      refuse(paste("CDEC control", reason))
    }
  }
  begin <- function(route, redirect_origin = NULL) {
    request <- list(op = "begin", route = route)
    if (!is.null(redirect_origin)) request$redirect_origin <- redirect_origin
    send(request)
    started <<- TRUE
  }
  observe <- function(info, err = NULL) {
    check()
    status <- info$status_code
    headers <- info$headers
    if (!length(headers) && identical(as.integer(status), 0L) &&
        inherits(err, c("curl_error_couldnt_resolve_host", "curl_error_couldnt_connect"))) {
      send(list(op = "no_connection"))
      return(invisible(NULL))
    }
    fields <- tryCatch(cdec_http_fields(headers, status), error = function(e)
      refuse("CDEC transport response headers incomplete"))
    send(list(op = "response", status = as.integer(status),
              retry_after = I(unname(fields$retry_after))))
    invisible(fields)
  }
  finish <- function() {
    check()
    if (started) send(list(op = "finish"))
    completed <<- TRUE
  }
  list(account = send, begin = begin, observe = observe, check = check, refuse = refuse, finish = finish,
       unissued = function() send(list(op = "no_connection")))
}

# Preserve duplicated fields. Only a complete response with a matching final
# status can authorize the next transfer. Obsolete folding is ambiguous.
cdec_http_fields <- function(raw, status) {
  stopifnot(is.raw(raw), length(raw) > 0, length(status) == 1L,
            !is.na(status), status >= 200L, status <= 599L)
  text <- rawToChar(raw)
  text <- gsub("\r\n", "\n", text, fixed = TRUE)
  stopifnot(endsWith(text, "\n\n"))
  blocks <- strsplit(text, "\n\n", fixed = TRUE)[[1]]
  lines <- strsplit(tail(blocks, 1L), "\n", fixed = TRUE)[[1]]
  expected <- paste0("^HTTP/[0-9.]+ ", as.integer(status), "( |$)")
  stopifnot(grepl(expected, lines[1L]), !any(grepl("^[ \t]", lines[-1L])))
  fields <- lines[-1L]
  stopifnot(all(grepl("^[!#$%&'*+.^_`|~a-zA-Z0-9-]+:", fields)))
  values <- function(name) {
    matched <- fields[startsWith(tolower(fields), paste0(name, ":"))]
    trimws(sub("^[^:]*:", "", matched), whitespace = "[ \t]")
  }
  list(retry_after = values("retry-after"), location = values("location"))
}

cdec_url <- function(url, base = NULL) {
  u <- curl::curl_parse_url(url, baseurl = base, decode = FALSE, params = FALSE)
  stopifnot(u$scheme %in% c("http", "https"), is.null(u$user), is.null(u$password))
  host <- sub("\\.$", "", tolower(u$host))
  covered <- identical(host, "cdec.water.ca.gov")
  if (covered) stopifnot(u$scheme == "https", is.null(u$port) || u$port == "443")
  port <- if (is.null(u$port) || (u$scheme == "https" && u$port == "443") ||
              (u$scheme == "http" && u$port == "80")) "" else paste0(":", u$port)
  list(url = u$url, path = u$path, covered = covered, origin = paste0(u$scheme, "://", host, port))
}

# Intercept every physical HTTP redirect before another request. For a redirected
# CDEC request the provenance is its approved logical entry point, never a query.
cdec_reservoir_transfer <- function(url, handle, timeout, control,
                                    transfer = curl::curl_fetch_memory,
                                    route = NULL) {
  endpoint <- cdec_url(url)
  if (!is.null(route) && (!endpoint$covered || endpoint$path != route)) control$refuse()
  t_end <- proc.time()[["elapsed"]] + timeout
  for (hop in 0:30) {
    if (endpoint$covered && is.null(route)) control$refuse()
    if (!is.null(route)) {
      origin <- if (endpoint$covered) NULL else endpoint$origin
      control$begin(route, origin)
    }
    remaining_ms <- floor(1000 * (t_end - proc.time()[["elapsed"]]))
    if (remaining_ms <= 0) {
      if (!is.null(route)) control$unissued()
      stop("Reservoir HTTP attempt timed out")
    }
    curl::handle_setopt(handle, followlocation = FALSE, timeout_ms = remaining_ms)
    resp <- tryCatch(transfer(endpoint$url, handle = handle), error = identity)
    err <- inherits(resp, "error")
    info <- if (err) curl::handle_data(handle) else resp
    if (!is.null(route)) control$observe(info, if (err) resp)
    if (err) stop(resp)
    if (info$status_code < 300L || info$status_code >= 400L) return(info$content)
    loc <- cdec_http_fields(info$headers, info$status_code)$location
    if (!length(loc)) return(info$content)
    if (length(loc) != 1L || !nzchar(loc) || hop == 30L) stop("Invalid reservoir redirect chain")
    endpoint <- cdec_url(loc, endpoint$url)
  }
}
