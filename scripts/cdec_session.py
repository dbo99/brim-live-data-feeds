"""Trusted per-builder supervisor interface. No caller-supplied URL, owner, clock or state write."""
import hashlib
import json
import re
import math
import time

from cdec_backoff import Hold, ROUTES, check, claim, finish, response_hold, validate_owner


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
        op = request.get("op")
        if op == "begin":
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
