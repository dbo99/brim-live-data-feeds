"""Offline CDEC admission and response rules. No hosted backend or credentials."""
import hashlib
import json
import re
from datetime import datetime, timezone
from email.utils import format_datetime

ORIGIN = "https://cdec.water.ca.gov"
ROUTES = {
    "swe": {"/dynamicapp/req/JSONDataServlet"},
    "reservoir": {"/dynamicapp/getAll", "/reportapp/javareports"},
}
MAX_TIME = 253402300799  # last representable UTC second in year 9999


class Hold(Exception):
    """Stop the covered CDEC phase; do not retry a transfer."""


def check(ok, why):
    if not ok:
        raise Hold(why)


def validate_owner(owner):
    check(isinstance(owner, dict) and set(owner) == {"feed", "run", "attempt", "job", "source"}
          and isinstance(owner["feed"], str) and owner["feed"] in ROUTES
          and all(type(owner[k]) is int and owner[k] > 0 for k in ("run", "attempt", "job"))
          and isinstance(owner["source"], str) and re.fullmatch("[0-9a-f]{40}", owner["source"]),
          "Unbound request provenance")


def timestamp(value):
    return type(value) is int and 0 <= value <= MAX_TIME


def deadline(value, observed):
    value = value.strip(" \t")
    if re.fullmatch(r"[0-9]+", value):
        digits = value.lstrip("0") or "0"
        if len(digits) <= 12:
            until = observed + int(digits)
            if timestamp(until):
                return until
        return None
    try:
        dt = datetime.strptime(value, "%a, %d %b %Y %H:%M:%S GMT").replace(tzinfo=timezone.utc)
        if format_datetime(dt, usegmt=True) == value and timestamp(int(dt.timestamp())):
            return int(dt.timestamp())
    except (ValueError, OverflowError, OSError):
        pass
    return None


def response_hold(owner, route, status, headers, observed):
    """One received response, before following Location or considering a retry.

    headers is a sequence of individual (name, value) pairs, without combining
    duplicate fields. observed is the trusted UTC receipt time rounded up.
    """
    validate_owner(owner)
    check(route in ROUTES[owner["feed"]] and type(status) is int and 100 <= status <= 599
          and timestamp(observed), "Unclassified CDEC response")
    values = []
    for name, value in headers:
        check(isinstance(name, str) and isinstance(value, str), "Unclassified response header")
        if name.lower() == "retry-after":
            values.append(value)
    if status != 429 and not values:
        return None
    until = deadline(values[0], observed) if len(values) == 1 else None
    return dict(state="hold", scope=ORIGIN, owner=owner, route=route, http_status=status,
                observed=observed, until=until, header_sha256=hashlib.sha256(
                    json.dumps(values, separators=(",", ":")).encode()).hexdigest())


CLEAR = {"scope": ORIGIN, "state": "clear"}


def claim(store, owner, now):
    """Own only the covered CDEC transfer phase. A crash leaves it unresolved."""
    validate_owner(owner)
    check(timestamp(now), "Missing trusted time")
    revision, prior = store.read()
    if prior != CLEAR:
        fields = {
            "state", "scope", "owner", "route", "http_status", "observed", "until", "header_sha256"
        }
        check(isinstance(prior, dict) and set(prior) in (fields, fields | {"redirect_origin_sha256"})
              and prior["state"] == "hold" and prior["scope"] == ORIGIN,
              "Busy, missing or unrecognized CDEC state")
        if "redirect_origin_sha256" in prior:
            check(isinstance(prior["redirect_origin_sha256"], str)
                  and re.fullmatch("[0-9a-f]{64}", prior["redirect_origin_sha256"]),
                  "Invalid redirect origin provenance")
        validate_owner(prior["owner"])
        check(prior["route"] in ROUTES[prior["owner"]["feed"]] and type(prior["http_status"]) is int
              and 100 <= prior["http_status"] <= 599 and timestamp(prior["observed"])
              and prior["observed"] <= now and isinstance(prior["header_sha256"], str)
              and re.fullmatch("[0-9a-f]{64}", prior["header_sha256"]),
              "Invalid hold evidence")
        check(timestamp(prior["until"]) and now >= prior["until"], "CDEC hold active or unresolved")
    # A competing claim or stale expiry calculation cannot overwrite a newer tip.
    return store.replace(revision, dict(scope=ORIGIN, state="owned", owner=owner))


def finish(store, ticket, owner, hold=None):
    """Called on positively classified completion or directive, never in finally."""
    revision, state = store.read()
    check(revision == ticket and state == dict(scope=ORIGIN, state="owned", owner=owner),
          "Lost ownership of CDEC phase")
    if hold is not None:
        check(hold["owner"] == owner and hold["state"] == "hold" and hold["scope"] == ORIGIN,
              "Mismatched refusal provenance")
    store.replace(ticket, CLEAR if hold is None else hold)
    if hold is not None:
        raise Hold("CDEC response requires a stop")
