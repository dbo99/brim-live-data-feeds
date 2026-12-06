"""Control transactions for the public Live repository. No provider calls."""
from datetime import datetime
import json
import math
import re
import time

from cdec_backoff import CLEAR, ORIGIN, ROUTES, Hold, check, timestamp, validate_owner
from cdec_record import FILE, REF, GitRecord, encode, oid

REPO = "dbo99/brim-live-data-feeds"
REPO_ID = 1247282299
RULE_PATH = "rules/branches/ops%2Fcdec-backoff?per_page=100"
HISTORY_RULES = {"deletion", "non_fast_forward"}


def public_state(value):
    """Reject extra keys before creating even an unreachable public Git object."""
    if value == CLEAR:
        return value
    check(isinstance(value, dict) and value.get("scope") == ORIGIN, "Invalid CDEC scope")
    owner = value.get("owner")
    validate_owner(owner)
    fields = {"scope", "state", "owner"}
    if value.get("state") == "owned":
        check(set(value) == fields, "Unexpected owner fields")
        return value
    if value["state"] == "unresolved":
        check(set(value) == fields | {"ticket","spent_sha256"} and owner["feed"] == "swe"
              and oid(value["ticket"]) and re.fullmatch("[0-9a-f]{64}", value["spent_sha256"]),
              "Unbound failed SWE accounting")
        return value
    fields.update(("route", "http_status", "observed", "until", "redirected"))
    check(set(value) == fields and value["state"] == "hold"
          and value["route"] in ROUTES[owner["feed"]]
          and type(value["http_status"]) is int and 100 <= value["http_status"] <= 599
          and timestamp(value["observed"]) and (value["until"] is None or timestamp(value["until"]))
          and type(value["redirected"]) is bool, "Unexpected public hold fields")
    return value


def export_terminal(record):
    if record == CLEAR:
        return CLEAR
    # Only the normalized deadline and public provenance leave the supervisor.
    # Exclude both raw provider fields and digests of low-entropy header values.
    allowed = ("scope", "state", "owner", "route", "http_status", "observed", "until")
    return public_state(dict({k: record[k] for k in allowed},
                             redirected="redirect_origin_sha256" in record))


def ruleset_instant(value):
    # Accept GitHub's zoned timestamps only at exactly representable precision.
    shape = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
    check(isinstance(value, str) and re.fullmatch(shape, value) and not value.endswith("-00:00"),
          "Invalid ruleset timestamp")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise Hold("Invalid ruleset timestamp") from None


def verify_rules(api, ruleset_id, rule_time):
    """An owner-reviewed no-bypass ruleset must still be active and unchanged."""
    check(type(ruleset_id) is int and ruleset_id > 0 and isinstance(rule_time, str), "Missing ruleset pin")
    version = ruleset_instant(rule_time)
    ruleset = api("GET", f"rulesets/{ruleset_id}")
    check(ruleset.get("id") == ruleset_id and ruleset.get("source") == REPO
          and ruleset.get("source_type") == "Repository" and ruleset.get("target") == "branch"
          and ruleset.get("enforcement") == "active"
          and ruleset.get("conditions") == {"ref_name": {"include": [REF], "exclude": []}}
          and {r["type"] for r in ruleset["rules"]} == HISTORY_RULES,
          "Control history protection changed")
    check(ruleset_instant(ruleset.get("updated_at")) == version, "Control ruleset revision changed")
    # GitHub can omit bypass_actors for a non-admin reader. The pinned version
    # must have been independently read as admin with an explicit empty list.
    if "bypass_actors" in ruleset:
        check(ruleset["bypass_actors"] == [], "Control ruleset has bypass actors")
    effective = api("GET", RULE_PATH)
    check(isinstance(effective, list) and len(effective) < 100 and
          {r["type"] for r in effective if r.get("ruleset_id") == ruleset_id
           and r.get("ruleset_source") == REPO and r.get("ruleset_source_type") == "Repository"}
          == HISTORY_RULES, "Control history rules not effective")


class PublicGitRecord(GitRecord):
    def __init__(self, api, ruleset_id, rule_time, *, qualification=False, prepared=None):
        super().__init__(api, record_prepared=prepared, qualification=qualification)
        self.ruleset_id = ruleset_id
        self.rule_time = rule_time

    def read_commit(self, rev):
        commit, state = super().read_commit(rev)
        return commit, public_state(state)

    def replace(self, expected, state):
        public_state(state)
        verify_rules(self.api, self.ruleset_id, self.rule_time)
        return super().replace(expected, state)


def can_claim(prior, now):
    public_state(prior)
    check(timestamp(now), "Untrusted clock")
    if prior != CLEAR:
        check(prior["state"] == "hold" and prior["observed"] <= now and
              timestamp(prior["until"]) and now >= prior["until"], "CDEC busy or backoff unresolved")


def claim_waiting(store, owner, now, expected, authenticate):
    validate_owner(owner)
    parent, prior = store.read()
    check(parent == oid(expected), "Ready marker predates current control tip")
    can_claim(prior, now)
    authenticate(store, parent, prior)
    return store.replace(parent, {"scope": ORIGIN, "state": "owned", "owner": owner})


def finish_owned(store, owner, ticket, raw, prepare_result, now):
    """Input is the authenticated read-only job output from this exact DAG."""
    check(isinstance(raw, str) and 0 < len(raw) <= 1024, "Missing or oversized terminal receipt")
    receipt = json.loads(raw)
    check(raw == encode(receipt).decode().rstrip("\n") and set(receipt) == {"ticket", "record"}
          and oid(ticket) == receipt["ticket"], "Unbound or noncanonical terminal receipt")
    record = public_state(receipt["record"])
    if record == CLEAR:
        check(prepare_result in ("success","phase_complete"), "Successful prepare evidence required for clearance")
    else:
        check(prepare_result in ("success","failure","phase_complete") and record["state"] == "hold"
              and record["owner"] == owner and record["observed"] <= now,
              "Conflicting hold evidence")
    rev, actual = store.read()
    check(rev == ticket and actual == {"scope": ORIGIN, "state": "owned", "owner": owner},
          "Stale or foreign terminal receipt")
    return store.replace(ticket, record)


class CollectorRecord:
    """Read-only adapter for the accepted Session. Its only outward signal is demand."""
    def __init__(self, reader, owner, signal, terminal, authenticate, *, wait_seconds=90,
                 clock=time.monotonic, pause=time.sleep, utc=time.time):
        self.reader, self.owner = reader, owner
        self.signal, self.terminal = signal, terminal
        self.clock, self.pause, self.wait_seconds = clock, pause, wait_seconds
        self.authenticate = authenticate
        self.utc = utc
        self.ticket = None
        self.closed = False

    def read(self):
        rev, state = self.reader.read()
        public_state(state)
        # The existing classifier checks a private receipt digest. Public reads
        # are admitted here by their own exact schema and finite expiry.
        if state["state"] != "owned":
            can_claim(state, math.floor(self.utc()))
            self.authenticate(self.reader, rev, state)
            return rev, CLEAR
        return rev, state

    def tip(self):
        return self.reader.tip()

    def replace(self, expected, record):
        check(not self.closed, "CDEC phase already closed")
        if record.get("state") == "owned":
            check(self.ticket is None and record["owner"] == self.owner, "Unexpected collector claim")
            self.signal(expected)
            end = self.clock() + self.wait_seconds
            while self.clock() < end:
                tip = self.tip()
                if tip != expected:
                    commit, actual = self.reader.read_commit(tip)
                    check([p["sha"] for p in commit["parents"]] == [expected]
                          and actual == record and self.tip() == tip, "Lost CDEC claim race")
                    self.ticket = tip
                    return tip
                self.pause(2)
            raise Hold("CDEC claim was not confirmed before the wait limit")
        check(self.ticket is not None and expected == self.ticket, "Unbound terminal transition")
        self.closed = True
        public = export_terminal(record)
        self.terminal(encode({"ticket": expected, "record": public}).decode().strip())
        self.final = public["state"]
        # The supervisor callback supplies the independent durable readback.
        return expected
