"""Single-record Git Data adapter. Caller injects an authenticated JSON API client."""
import base64
import hashlib
import json
import re
import uuid

from cdec_backoff import CLEAR, ORIGIN, Hold, check, validate_owner

REF = "refs/heads/ops/cdec-backoff"
FILE = "cdec-backoff.json"


def encode(record):
    return (json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")


def oid(value):
    check(isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value), "Invalid Git identity")
    return value


def blob_id(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


class GitRecord:
    """One pre-existing ref. Each proposed child has exactly the observed parent."""

    def __init__(self, api, record_prepared=None, *, qualification=False):
        self.api = api
        self.record_prepared = record_prepared
        self.prefix = "Qualify CDEC control (provider-denied fixture) " if qualification else "Advance CDEC transport control "

    def tip(self):
        ref = self.api("GET", "git/ref/heads/ops/cdec-backoff")
        check(ref["ref"] == REF and ref["object"]["type"] == "commit", "Invalid control ref")
        return oid(ref["object"]["sha"])

    def _read_tip(self):
        rev = self.tip()
        commit, state = self.read_commit(rev)
        return rev, commit, state

    def read(self):
        rev, _, state = self._read_tip()
        return rev, state

    def read_commit(self, rev):
        commit = self.api("GET", "git/commits/" + oid(rev))
        tree = oid(commit["tree"]["sha"])
        check(commit["sha"] == rev, "Control commit mismatch")
        listing = self.api("GET", "git/trees/" + tree)
        check(listing["sha"] == tree and listing["truncated"] is False and len(listing["tree"]) == 1,
              "Unexpected control tree")
        item = listing["tree"][0]
        check((item["path"], item["type"], item["mode"]) == (FILE, "blob", "100644"),
              "Unexpected control entry")
        blob = oid(item["sha"])
        response = self.api("GET", "git/blobs/" + blob)
        check(response["sha"] == blob and response["encoding"] == "base64"
              and 0 < response["size"] <= 32768, "Invalid control blob")
        raw = base64.b64decode("".join(response["content"].split()), validate=True)
        check(len(raw) == response["size"] and blob_id(raw) == blob, "Control content mismatch")
        state = json.loads(raw)
        check(encode(state) == raw and (len(raw) <= 4096 or (state.get("state") == "unresolved"
              and "component" in state)), "Noncanonical control record")
        return commit, state

    def replace(self, expected, record, *, before_claim=None):
        expected = oid(expected)
        data = encode(record)
        entry = {"path": FILE, "type": "blob", "mode": "100644", "content": data.decode("ascii")}
        tree = oid(self.api("POST", "git/trees", {"tree": [entry]})["sha"])
        commit = self.api("POST", "git/commits", {
            "message": self.prefix + uuid.uuid4().hex, "parents": [expected], "tree": tree,
        })
        child = oid(commit["sha"])
        check(commit["tree"]["sha"] == tree and [p["sha"] for p in commit["parents"]] == [expected],
              "Control parent/tree mismatch")
        if self.record_prepared is not None and record.get("state") in ("clear", "hold", "unresolved"):
            self.record_prepared({"parent": expected, "child": child,
                                  "record_sha256": hashlib.sha256(data).hexdigest()})
        if before_claim is not None:
            check(record["state"] == "owned", "Expected ownership transition")
            before_claim()  # After object creation, immediately before the sole non-force update.
        try:
            self.api("PATCH", "git/refs/heads/ops/cdec-backoff", {"sha": child, "force": False})
        except Exception:
            # A dropped reply may follow a successful update. No second PATCH.
            pass
        try:
            actual, observed, content = self._read_tip()
        except Hold as exc:
            if str(exc) != "Control API response unavailable":
                raise
            actual, observed, content = self._read_tip()
        if record.get("state") == "owned":
            # Only a different run's direct sibling proves contention. Never
            # use a successor, an unchanged parent or the PATCH reply as a grant.
            direct = [p["sha"] for p in observed["parents"]] == [expected]
            if (direct and actual not in (expected, child) and content.get("state") == "owned"
                    and content["owner"]["run"] != record["owner"]["run"]):
                raise Hold("Competing CDEC claim on same parent")
            check(direct and actual == child and content == record, "CDEC claim unconfirmed")
            return child
        if actual != child and record.get("state") in ("hold", "clear"):
            # An immediately eligible peer may already own the next revision.
            # A terminal transition may use positive ancestry proof. A claim may not.
            if [p["sha"] for p in observed["parents"]] == [child]:
                _, content = self.read_commit(child)
                actual = child
        check(actual == child and content == record, "Control update unconfirmed")
        return child


def inspect_interruption(store, owner, verified_job, prepared):
    """Read-only owner reconciliation. Inputs require independently authenticated evidence.

    Only the trusted supervisor can produce the reviewed terminal intent. No
    candidate is inferred from child output or from a successful Actions exit.
    """
    validate_owner(owner)
    check(verified_job["id"] == owner["job"] and verified_job["run_id"] == owner["run"]
          and verified_job["run_attempt"] == owner["attempt"] and verified_job["head_sha"] == owner["source"]
          and verified_job["status"] == "completed" and verified_job["name"] == "prepare-candidate",
          "Original owner still active or unverified")
    check(isinstance(prepared, dict) and set(prepared) == {"parent","child","record_sha256"},
          "Missing terminal writer evidence")
    parent, child = oid(prepared["parent"]), oid(prepared["child"])
    _, prior = store.read_commit(parent)
    commit, target = store.read_commit(child)
    check(prior == {"scope": ORIGIN, "state":"owned", "owner":owner}
          and [p["sha"] for p in commit["parents"]] == [parent]
          and hashlib.sha256(encode(target)).hexdigest() == prepared["record_sha256"],
          "Terminal intent does not descend from the exact owner")
    check(target == CLEAR or (target.get("state") == "hold" and target.get("scope") == ORIGIN
                              and target.get("owner") == owner), "Unexpected terminal transition")
    tip, _ = store.read()
    if tip == child:
        return "already_recorded"
    check(tip == parent, "Control history advanced; never replay")
    return "owner_review_exact_prepared_child"


class LiveAPI:
    """Fixed public Live API. A real read-only token is required in the collector job."""
    recovery_reader = False

    def __init__(self, token, *, writer=False, recovery_reader=False):
        from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self, *args):
                return None

        self.writer = writer
        self.recovery_reader = recovery_reader
        self._token = token
        self._open = build_opener(ProxyHandler({}), NoRedirect()).open
        self._base = "https://api.github.com/repos/dbo99/brim-live-data-feeds"
        repo = self("GET", "")
        check(repo["id"] == 1247282299 and repo["full_name"] == "dbo99/brim-live-data-feeds"
              and repo["private"] is False and repo["default_branch"] == "main",
              "Control repository identity mismatch")

    def __call__(self, method, path, body=None):
        from urllib.request import Request
        from urllib.error import HTTPError, URLError

        allowed = {
            "GET": r"(?:|git/ref/heads/ops/cdec-backoff|git/(?:commits|trees|blobs)/[0-9a-f]{40}|rulesets/[0-9]+|rules/branches/ops%2Fcdec-backoff\?per_page=100|actions/runs/[0-9]+/attempts/1(?:/jobs\?per_page=100)?|actions/runs/[0-9]+/artifacts\?per_page=100(?:&name=cdec-ready-[0-9a-f-]+)?)",
            "POST": r"git/(?:commits|trees)",
            "PATCH": r"git/refs/heads/ops/cdec-backoff",
        }
        check(method == "GET" or self.writer, "Read-only collector")
        swe_state_read = (self.writer or self.recovery_reader) and method == "GET" and path in ("actions/workflows/288862661", "actions/workflows/437830969")
        check(swe_state_read or (method in allowed and re.fullmatch(allowed[method], path)),
              "Invalid control API operation")
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "brim-cdec-control",
                   "Authorization": "Bearer " + self._token, "Content-Type": "application/json"}
        req = Request(self._base + ("/" + path if path else ""), method=method, headers=headers,
                      data=encode(body) if body is not None else None)
        try:
            with self._open(req, timeout=10) as response:
                data = response.read(65537)
                check(200 <= response.status < 300 and len(data) <= 65536, "Invalid control API response")
                return json.loads(data)
        except HTTPError as exc:
            exc.close()
            raise Hold("Control API HTTP " + str(exc.code)) from None
        except (URLError, OSError, ValueError):
            raise Hold("Control API response unavailable") from None
