"""Trusted per-builder supervisor interface. No caller-supplied URL, owner, clock or state write."""
import hashlib
import json
import re
import math
import time

from cdec_backoff import Hold, ROUTES, check, claim, deadline, timestamp, finish, response_hold, validate_owner


BODY_LIMIT = 4 * 1024**2
TOTAL_LIMIT = 64 * 1024**2
SWE_LIMITS = {"NRCS": 32, "CDEC": 288}
KINDS = {"ok", "no_measurement", "transport_error", "curl_error_couldnt_resolve_host",
         "curl_error_couldnt_connect", "curl_error_operation_timedout", "curl_error_filesize_exceeded"}


def spend_totals(rows):
    """Replay the write-ahead reservations; an incomplete body consumes its whole allowance."""
    counts = dict.fromkeys(SWE_LIMITS, 0)
    known = charged = 0
    check(isinstance(rows, list) and len(rows) <= sum(SWE_LIMITS.values()), "Invalid SWE ledger length")
    for index, row in enumerate(rows):
        check(isinstance(row, list) and len(row) == 6, "Invalid SWE ledger entry")
        provider, size, status, kind, backoff, headers_complete = row
        check(provider in counts and type(size) is int and type(status) is int
              and (status == 0 or 100 <= status <= 599) and kind in KINDS
              and (backoff in ("unknown","indefinite","none") or timestamp(backoff)),
              "Invalid SWE ledger row")
        allowance = min(BODY_LIMIT, TOTAL_LIMIT - charged)
        check(allowance > 0 and counts[provider] < SWE_LIMITS[provider], "SWE budget exhausted")
        check((kind == "ok" and 0 <= size <= allowance)
              or (kind != "ok" and size == -1), "Invalid SWE measurement")
        check(type(headers_complete) is bool and (not headers_complete or status >= 200)
              and (headers_complete or backoff != "none" or kind in
                   ("curl_error_couldnt_connect", "curl_error_couldnt_resolve_host")),
              "Inconsistent SWE headers")
        check(kind != "no_measurement" or (index == len(rows)-1 and status == 0 and backoff == "unknown"),
              "Unpaired SWE reservation")
        check(kind != "ok" or status >= 200, "Unidentified SWE response")
        check(not (status == 429 and backoff == "none"), "Missing backoff")
        counts[provider] += 1
        known += max(size, 0)
        charged += allowance if size == -1 else size
    return counts, known, charged


class Session:
    def __init__(self, store, owner, clock=time.time):
        validate_owner(owner)
        self.store = store
        self.owner = owner.copy()
        self.clock = clock
        self.ticket = self.pending = None
        self.closed = False
        self.failed = False
        self.finished = False
        self.spend = []
        self.accounting_error = False
        self.component_interrupted = False

    def handle(self, request):
        try:
            return self._handle(request)
        except Exception:
            # Fail sticky even if the R builder catches an error or tries another route.
            self.closed = True
            self.failed = True
            raise

    def _handle(self, request):
        check(not self.closed and type(request) is dict, "Closed or invalid CDEC session")
        check(not self.component_interrupted, "CDEC component already interrupted")
        op = request.get("op")
        if op in ("reserve", "measurement"):
            try:
                self.account(request)
            except Exception:
                self.accounting_error = True
                raise
            return
        if op == "begin":
            check(not getattr(self.store, "cdec_excluded", False), "CDEC excluded for this SWE run")
            route = request.get("route")
            origin = request.get("redirect_origin")
            if "redirect_origin" in request:
                check(self.owner["feed"] == "reservoir" and isinstance(origin, str) and len(origin) <= 270
                      and re.fullmatch(r"https?://(?:[a-z0-9.-]+|\[[a-f0-9:]+\])(?::[0-9]{1,5})?", origin),
                      "Unclassified redirect origin")
            check(set(request) in ({"op", "route"}, {"op", "route", "redirect_origin"})
                  and route in ROUTES[self.owner["feed"]]
                  and self.pending is None, "Unknown route or incomplete preceding response")
            if self.ticket is None:
                self.ticket = claim(self.store, self.owner, math.floor(self.clock()))
            else:
                check(self.store.tip() == self.ticket, "CDEC ownership changed")
            self.pending = (route, origin)
            return
        check(self.ticket is not None, "Missing CDEC ownership")
        if op == "finish":
            check(set(request) == {"op"} and self.pending is None, "Unclassified CDEC transfer")
            self.closed = True
            finish(self.store, self.ticket, self.owner)
            self.finished = True
            return
        check(self.pending is not None, "Unexpected CDEC response")
        if op == "no_connection":
            check(set(request) == {"op"}, "Invalid connection outcome")
            if self.owner["feed"] == "swe" and self.spend:
                last = self.spend[-1]
                if last[:3] == ["CDEC", -1, 0] and last[3] in (
                        "curl_error_couldnt_resolve_host", "curl_error_couldnt_connect"):
                    last[4] = "none"  # the transport confirmed zero headers and no connection
        else:
            check(set(request) == {"op", "status", "retry_after"} and op == "response",
                  "Invalid CDEC response evidence")
            values = request["retry_after"]
            check(type(values) is list and all(isinstance(v, str) for v in values),
                  "Invalid Retry-After fields")
            route, origin = self.pending
            held = response_hold(self.owner, route, request["status"],
                                 [("retry-after", v) for v in values], math.ceil(self.clock()))
            if held:
                if origin is not None:
                    held["redirect_origin_sha256"] = hashlib.sha256(origin.encode("ascii")).hexdigest()
                finish(self.store, self.ticket, self.owner, held)
        self.pending = None

    def account(self, request):
        check(self.owner["feed"] == "swe", "Unexpected SWE meter")
        if request["op"] == "reserve":
            provider = request["provider"]
            check(set(request) == {"op","provider"} and (not self.spend or self.spend[-1][3] != "no_measurement")
                  and (provider != "CDEC" or self.pending is not None), "Unpaired SWE reservation")
            row = [provider, -1, 0, "no_measurement", "unknown", False]
            spend_totals(self.spend + [row])
            self.spend.append(row)
            return
        check(self.spend and self.spend[-1][3] == "no_measurement" and
              set(request) == {"op","size","code","kind","complete_headers","retry"}, "Unpaired SWE measurement")
        headers, values = request["complete_headers"], request["retry"]
        code = request["code"]
        check(type(headers) is bool and isinstance(values,list) and all(isinstance(v,str) for v in values)
              and (not headers or 200 <= code <= 599) and (headers or not values)
              and request["kind"] != "no_measurement", "Invalid response classification")
        backoff = "none" if headers else "unknown"
        if values or code == 429:
            until = deadline(values[0], math.ceil(self.clock())) if len(values) == 1 else None
            backoff = "indefinite" if until is None else until
        row = [self.spend[-1][0], request["size"], code, request["kind"], backoff, headers]
        spend_totals(self.spend[:-1] + [row])
        self.spend[-1] = row
        self.component_interrupted = (row[0:3] == ["CDEC", -1, 0] and row[4:] == ["unknown", False]
                                      and row[3] in ("transport_error", "curl_error_operation_timedout"))

    def message(self, raw):
        try:
            check(len(raw) <= 8192, "Oversized response metadata")
            self.handle(json.loads(raw))
        except Exception:
            self.closed = True
            self.failed = True
            return b"HOLD\n"
        return b"OK\n"


def owner_from_job(feed, source_sha, run, jobs):
    """Authenticate input provenance in the trusted launcher before entering the collector.

    Supply the run-attempt and its complete jobs response from authenticated Live
    metadata. The release separately pins the permitted workflow/source closure.
    """
    workflow = {"swe": (288862661, ".github/workflows/build-snow-pillow-latest.yml"),
                "reservoir": (281942719, ".github/workflows/build-cdec-reservoir-feed.yml")}
    wid, path = workflow[feed]
    check(run["repository"]["id"] == 1247282299 and run["workflow_id"] == wid
          and run["path"] == path and run["head_branch"] == "main" and run["head_sha"] == source_sha
          and run["event"] in ("schedule", "workflow_dispatch") and run["status"] == "in_progress",
          "Unexpected collector workflow or source")
    rows = jobs["jobs"]
    check(jobs["total_count"] == len(rows) and len({r["id"] for r in rows}) == len(rows),
          "Incomplete collector jobs")
    matches = [r for r in rows if r["name"] == "prepare-candidate"]
    check(len(matches) == 1, "Ambiguous collector job")
    job = matches[0]
    check(job["run_id"] == run["id"] and job["run_attempt"] == run["run_attempt"]
          and job["head_sha"] == source_sha and job["status"] == "in_progress",
          "Collector job provenance mismatch")
    owner = dict(feed=feed, run=run["id"], attempt=run["run_attempt"], job=job["id"], source=source_sha)
    validate_owner(owner)
    return owner
