"""Admit one bounded SWE acquisition per eligible Pacific slot."""
from datetime import date, datetime, time, timedelta, timezone
from itertools import product
from typing import NamedTuple
from pathlib import Path
from time import sleep
from zoneinfo import ZoneInfo
import hashlib
import json
import os
import re
import signal
import subprocess
import sys

from cdec_backoff import CLEAR, validate_owner
from cdec_live import REPO_ID, can_claim, public_state
from cdec_live_jobs import (SWE410_GRAPH, SWE410_OWNER, available_evidence, incident_graph,
                            incident_release, phase_receipt, recorded_outcome, spend_name, utc,
                            PR104_SOURCE, verify_reviewed_child)
from cdec_record import GitRecord, encode, oid
from cdec_session import spend_totals

WORKFLOW = ".github/workflows/build-snow-pillow-latest.yml"
SHARED = {288862661, 287560809, 398301342, 281942719}
SOURCE = (WORKFLOW, ".github/actions/setup-r-hardened", "scripts/configure_apt_mirror_order.sh",
          "scripts/snow_pillow_daily_gate.py", "scripts/snow_pillow_daily_http.R",
          "scripts/cdec_control.R", "scripts/cdec_record.py", "scripts/cdec_session.py",
          "scripts/cdec_backoff.py", "scripts/cdec_supervise.py",
          ".github/workflows/cdec-live-control.yml", ".github/actions/cdec-controlled-build",
          "scripts/cdec_live.py", "scripts/cdec_live_jobs.py", "scripts/cdec_control_entry.py",
          "scripts/cdec_linux_child.py",
          "scripts/build_snow_pillow_latest.R", "scripts/snow_pillow_partial_refresh_helpers.R",
          "scripts/snow_pillow_publisher.py", "scripts/main_publisher.py", "scripts/pages_release_record.py",
          "data/input/snow_pillow_station_index.csv", "data/input/snow_pillow_swe_normal_medians.csv")
PRODUCT = tuple("docs/data/snow_pillow_" + suffix for suffix in
                ("latest.geojson", "latest_summary.json", "current_wy_trace.csv", "current_wy_trace_summary.json"))


PACIFIC = ZoneInfo("America/Los_Angeles")
SWE_ID = 288862661
AM_CRON, PM_CRON = "7 7 * * *", "7 23 * * *"
TRIGGER_ACTOR = 369188323
BUILD = "Build isolated Snow Pillow candidate"


# Bind queue enrollment to reviewed release trees and authenticated main events.
QUEUED_WORKFLOWS = {
    287560809: ".github/workflows/build-scan-soil-moisture-latest.yml",
    398301342: ".github/workflows/build-snotel-sms-current-wy.yml",
    SWE_ID: WORKFLOW,
}


def peer_queue_source(text):
    # A step display name cannot change its job's provider lock.
    label = r"(?m)^      - name: (?:[A-Za-z][^\r\n]*|\$\{\{ [^\r\n]+ \}\})$"
    return re.sub(label, "      - name:", text)


def queued_under_lock(run, reviewed):
    path = QUEUED_WORKFLOWS.get(run["workflow_id"])
    if (not reviewed or path is None or run["event"] not in ("schedule", "workflow_dispatch")
            or run["head_branch"] != "main" or run["run_attempt"] != 1
            or (run.get("repository") or {}).get("id") != REPO_ID
            or (run.get("head_repository") or {}).get("id") != REPO_ID
            or run["path"] != path or not re.fullmatch("[0-9a-f]{40}", run["head_sha"])):
        return False
    observed = peer_queue_source(git("show", run["head_sha"] + ":" + path))
    return any(observed == peer_queue_source(git("show", release + ":" + path))
               for release in (reviewed, PR104_SOURCE))


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


class Opportunity(NamedTuple):
    day: date
    period: str

    @property
    def key(self):
        return f"{self.day}-{self.period}"

    @property
    def cutoff(self):
        return self.day if self.period == "PM" else self.day - timedelta(days=1)

    @property
    def release(self):
        if self.period == "AM":
            edge = datetime.combine(self.day, time(23, 7), PACIFIC)
        else:
            tomorrow = self.day + timedelta(days=1)
            edge = datetime.combine(tomorrow, time.min if (tomorrow.month, tomorrow.day) == (10, 1)
                                    else time(7, 7), PACIFIC)
        return edge.astimezone(timezone.utc)


def opportunity(created):
    # Creation owns the opportunity for all phases. An overnight PM is
    # yesterday's grant, even if the runner or a second route starts today.
    local = created.astimezone(PACIFIC)
    if local.time() < time(7, 7):
        return Opportunity(local.date() - timedelta(days=1), "PM")
    return Opportunity(local.date(), "AM" if local.time() < time(23, 7) else "PM")


def fetch_cutoff(created):
    return opportunity(created).cutoff


def standing_bindings(raw):
    # Only an exact, separately authorized NRCS spent receipt may resolve
    # missing directive evidence. A known restriction is checked independently.
    base, *items = raw.split(";")
    require(not items or base.startswith("slots-v1/"), "Invalid historical decisions")
    require(len(items) <= 32 and len(set(items)) == len(items)
            and all(re.fullmatch(r"nrcs=[0-9a-f]{64}", item) for item in items),
            "Invalid historical decisions")
    return base, set(items)


def checkpoint_fields(base):
    fields = base.split("/")
    # The extension is part of the authority and publisher receipt digest.
    # Older five-field readers fail closed on this form.
    if len(fields) == 6:
        require(re.fullmatch(r"zero-v1-[0-9a-f]{64}", fields.pop()), "Invalid SWE transition proof")
    require(len(fields) == 5 and fields[0] == "slots-v1"
            and re.fullmatch(r"after-[1-9][0-9]{0,19}", fields[4]),
            "Expected settled standing SWE authority")
    _, first, source, prior, anchor = fields
    day = date.fromisoformat(first)
    require(first == day.isoformat(), "Expected canonical SWE first day")
    return day, oid(source), oid(prior), int(anchor[6:])


def slot(env, now, created, actor=None):
    retention = env.get("GITHUB_RETENTION_DAYS", "")
    require(re.fullmatch(r"[1-9][0-9]{0,3}", retention) and int(retention) >= 35,
            "Repository receipt retention below 35 days or unknown")
    base, _ = standing_bindings(env.get("SWE_CLEARANCE", ""))
    first, source, prior, anchor = checkpoint_fields(base)
    event = env["GITHUB_EVENT_NAME"]
    require(event in {"schedule", "workflow_dispatch"}
            and (event != "schedule" or env["SWE_CRON"] in {AM_CRON, PM_CRON})
            and env["GITHUB_REPOSITORY"] == "dbo99/brim-live-data-feeds"
            and env["GITHUB_REF"] == "refs/heads/main"
            and env["GITHUB_WORKFLOW_REF"] == f'dbo99/brim-live-data-feeds/{WORKFLOW}@refs/heads/main'
            and env["GITHUB_RUN_ATTEMPT"] == "1" and env.get("NRCS_HOLD") == "false",
            "Uncleared SWE event")
    window = opportunity(created)
    intended = env.get("SWE_SLOT", "")
    if event == "workflow_dispatch" and (actor or {}).get("type") == "Bot":
        require(actor["id"] == TRIGGER_ACTOR and intended == window.key, "Unbound SWE App slot")
    else:
        require(not intended and (event == "schedule" or (actor or {}).get("type") == "User"),
                "Unexpected SWE slot selection")
    day = window.day
    # A same-WY pre-start arrival still needs authenticated history and a
    # matching product. Only start may report it and no phase may spend it.
    require(first.year + (first.month >= 10) == day.year + (day.month >= 10),
            "Outside standing SWE water year")
    require(created <= now, "SWE event creation in the future")
    return source, prior, anchor, first, window


def has_headroom(window, phase, now):
    reserve = {"start": 80, "acquire": 50, "publish": 20}[phase]
    return now.astimezone(timezone.utc) + timedelta(minutes=reserve) < window.release


def require_headroom(window, phase, now):
    require(has_headroom(window, phase, now),
            f"Insufficient SWE {phase} headroom before release for {window.key}")


def github(endpoint):
    return json.loads(subprocess.check_output(
        ["gh", "api", "repos/dbo99/brim-live-data-feeds/" + endpoint], timeout=15))


def complete(result, key):
    rows = result[key]
    require(len({r["id"] for r in rows}) == len(rows) == result["total_count"],
            "Incomplete GitHub inventory")
    return rows


def jobs(run, get):
    rows = complete(get(f"actions/runs/{run['id']}/jobs?filter=all&per_page=100"), "jobs")
    require(rows and all(j["run_id"] == run["id"] and j["head_sha"] == run["head_sha"]
                         and j["run_attempt"] == run["run_attempt"] for j in rows),
            "Missing or mismatched jobs")
    return rows


def controlled_reservoir(run, source):
    # Only the enrolled production transport can overlap on its non-CDEC work.
    path = ".github/workflows/build-cdec-reservoir-feed.yml"
    if (not source or run["workflow_id"] != 281942719 or run.get("path") != path
            or run.get("event") not in ("schedule", "workflow_dispatch")
            or run.get("head_branch") != "main" or run.get("run_attempt") != 1
            or (run.get("repository") or {}).get("id") != 1247282299
            or (run.get("head_repository") or {}).get("id") != 1247282299
            or not re.fullmatch("[0-9a-f]{40}", run.get("head_sha") or "")):
        return False
    return not git("diff", "--name-only", source, run["head_sha"], "--", path,
                   "scripts/build_cdec_reservoir_latest.R", *SOURCE)


class MovingInventory(ValueError):
    """Only inconsistent active-run listings can justify a fresh sweep."""


def nonconflict(run_id, get, source=None):
    seen = {}
    peer_reads = 0  # At most ten job inventories beyond the 20 run listings.

    states = ("queued", "in_progress", "requested", "waiting", "pending")
    for workflow, status in product(sorted(SHARED), states):
        path = f"actions/workflows/{workflow}/runs?per_page=100&status={status}"
        label = f"workflow={workflow} status={status}"
        page = get(path)
        require(isinstance(page, dict), f"Incomplete GitHub inventory: malformed {label}")
        rows, total = page.get("workflow_runs"), page.get("total_count")
        require(isinstance(rows, list) and type(total) is int and total >= 0
                and all(isinstance(r, dict) and type(r.get("id")) is int and r["id"] > 0
                        for r in rows), f"Incomplete GitHub inventory: malformed {label}")
        unique = len({r["id"] for r in rows})
        counts = f"{label} returned={len(rows)} unique={unique} expected={total}"
        require(max(total, len(rows)) <= 100, f"Incomplete GitHub inventory: excessive {counts}")
        mismatch = None
        if not unique == len(rows) == total:
            mismatch = f"Incomplete GitHub inventory: {counts}"
        # Never discard a known competitor just because its page was inconsistent.
        for run in rows:
            identity = (workflow, run.get("head_sha"), run.get("run_attempt"))
            require(run.get("workflow_id") == workflow and run.get("status") in states
                    and (run["id"] != run_id or workflow == SWE_ID)
                    and seen.get(run["id"], identity) == identity,
                    f"Inconsistent shared workflow identity: {counts}")
            if run["status"] != status or run["id"] in seen:
                mismatch = mismatch or f"Inconsistent shared status or repeated run: {counts}"
            seen[run["id"]] = identity
            if run["id"] == run_id or controlled_reservoir(run, source):
                continue
            if run["status"] != "in_progress" and queued_under_lock(run, source):
                continue
            # Unknown workflow versions need positive job-level release evidence.
            peer_reads += 1
            require(peer_reads <= 10, f"Shared inventory read limit: {label}")
            peer_jobs = jobs(run, get)
            prep = [j for j in peer_jobs if j["name"] == "prepare-candidate"]
            if (len(prep) == 1 and prep[0]["status"] in ("pending", "waiting", "queued")
                    and all(j["name"] in ("prepare-candidate", "publish-to-main") or
                            (workflow == 287560809 and j["name"] == "refuse-private-acquisition"
                             and j["status"] == "completed" and j["conclusion"] == "skipped"
                             and not j["steps"]) for j in peer_jobs)
                    and queued_under_lock(run, source)):
                continue
            require(len(prep) == 1 and prep[0]["status"] == "completed"
                    and prep[0]["conclusion"] in {"success", "skipped"}
                    and all(j["status"] == "completed" or j["name"] == "publish-to-main"
                            for j in peer_jobs),
                    f"Competing or unknown provider preparation: {label}")
        if mismatch:
            raise MovingInventory(mismatch)


def check_shared_activity(current, get, source, window):
    try:
        return nonconflict(current["id"], get, source)
    except MovingInventory as error:
        print(f"SWE active inventory changed: {error}", file=sys.stderr)

    # One independent sweep, including its job-budget check, in the Linux gate
    # process. Bound the entire extension, even during a slow gh or git call.
    def expired(*_):
        raise TimeoutError("SWE active inventory refresh expired")

    seconds = 45
    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(seconds)
    try:
        end = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        require_headroom(window, "acquire", end)
        prep, = [j for j in jobs(current, get) if j["name"] == "prepare-candidate"]
        # Leave 25 minutes for the build and five for binding and validation.
        started = utc(prep["started_at"])
        require(prep["status"] == "in_progress" and started <= datetime.now(timezone.utc).timestamp()
                and end.timestamp() < started + 30 * 60,
                "Insufficient SWE preparation headroom for inventory refresh")
        sleep(1)
        nonconflict(current["id"], get, source)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def waiting_for_swe_lock(run, get, source):
    if run["workflow_id"] != SWE_ID or not queued_under_lock(run, source):
        return False
    pending = {"queued", "pending", "waiting", "requested"}
    if run["status"] in pending:
        return True
    if run["status"] != "in_progress":
        return False
    peers = jobs(run, get)
    return (sum(job["name"] == "prepare-candidate" for job in peers) == 1
            and all(job["name"] in ("prepare-candidate", "publish-to-main")
                    and job["status"] in pending for job in peers))


def git(*args):
    return subprocess.check_output(["git", *args], text=True, timeout=30).strip()


def created_at(run):
    return datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))


def product_commit(rev):
    commit = git("log", "-1", "--format=%H", rev, "--", *PRODUCT)
    require(re.fullmatch("[0-9a-f]{40}", commit), "Missing product history")
    return commit


def verify_successor(previous, commit, run_id, source, attempt):
    if previous == commit:
        return  # A successful publisher may retain its unchanged canonical product.
    require(product_commit(commit + "^") == previous and
            git("show", "-s", "--format=%s", commit) ==
            f"Update snow pillow SWE latest feed (run {run_id})", "Wrong SWE publication")
    import pages_release_record as pages
    import snow_pillow_publisher as snow
    return pages.verify_publication(Path.cwd(), snow, commit, source, run_id, attempt)


def completed_jobs(run, get):
    records = jobs(run, get)
    named = {j["name"]: j for j in records}
    require(len(records) == 2 and set(named) == {"prepare-candidate", "publish-to-main"}
            and all(j["status"] == "completed" for j in records), "Unknown SWE job graph")
    return named["prepare-candidate"], named["publish-to-main"]


CANDIDATE_STEPS = (BUILD, "Validate and describe Snow Pillow candidate artifact",
                   "Upload validated Snow Pillow publication candidate")


def outcomes(job, names):
    return [(step["name"], step["conclusion"]) for step in job["steps"] if step["name"] in names]


def skipped_acquisition(run, prep, pub):
    if pub["conclusion"] != "skipped" or pub["steps"]:
        return False
    if prep["conclusion"] == "skipped" and not prep["steps"]:
        return run["event"] == "schedule" and run["conclusion"] in ("skipped", "success")
    return (prep["conclusion"] == run["conclusion"] and run["conclusion"] in ("failure", "success")
            and outcomes(prep, CANDIDATE_STEPS) == [(name, "skipped") for name in CANDIDATE_STEPS])


def artifact_bytes(artifact_id):
    require(type(artifact_id) is int and artifact_id > 0, "Invalid SWE artifact ID")
    return subprocess.check_output(["gh","api",
        f"repos/dbo99/brim-live-data-feeds/actions/artifacts/{artifact_id}/zip"], timeout=20)


def protected_descendant(get, ancestor, tip):
    if tip != ancestor:
        comparison = get(f"compare/{oid(ancestor)}...{oid(tip)}?per_page=1")
        require(comparison["status"] == "ahead" and comparison["merge_base_commit"]["sha"] == ancestor,
                "Disconnected CDEC terminal evidence")


def reconciled_tip(store, tip, state, terminal, api, now):
    can_claim(state, now)
    if tip != terminal:
        available_evidence(store, tip, state, None,
                           lambda owner, ticket: recorded_outcome(api, os.environ, owner, ticket),
                           os.environ.get("SWE410_RELEASE"))


def verify_component(get, env, owner, marker):
    from cdec_live_jobs import verify_component_child
    api = lambda method, path: get(path)
    store = GitRecord(api)
    from cdec_live import verify_rules
    verify_rules(api, int(env["CDEC_RULESET_ID"]), env["CDEC_RULESET_VERSION"])
    ticket, digest = marker
    tip = store.tip()
    if tip == ticket:
        return None
    comparison = get(f"compare/{oid(ticket)}...{oid(tip)}?per_page=1")
    require(comparison["status"] == "ahead" and comparison["merge_base_commit"]["sha"] == ticket
            and len(comparison["commits"]) == 1, "Disconnected component accounting")
    child = oid(comparison["commits"][0]["sha"])
    state = verify_component_child(store, child, env)
    if state is not None:
        require(state["owner"] == owner and state["ticket"] == ticket
                and state["spent_sha256"] == digest, "Component does not belong to this producer")
    return state


def check_component_files(root, env, get, *, prepare=False):
    from cdec_live_jobs import component_marker, product_binding
    import time as clock
    run_id = int(env["GITHUB_RUN_ID"])
    # Every publishing decision uses native step identity independently of candidate metadata.
    # Non-component preparation has no accounting handoff to wait for.
    if prepare and not env.get("SWE_COMPONENT_MARKER","").startswith("component "):
        return
    run = {"id":run_id, "run_attempt":1, "head_sha":env["GITHUB_SHA"]}
    limit = clock.monotonic() + 90
    while True:
        prep, = [j for j in jobs(run, get) if j["name"] == "prepare-candidate"]
        marker = component_marker(prep)
        if marker or not prepare:
            break
        require(clock.monotonic() < limit, "Missing native component close")
        clock.sleep(3)
    if prepare:
        require("component " + " ".join(marker) == env["SWE_COMPONENT_MARKER"],
                "Native component differs from supervisor output")
    source = json.loads((root / PRODUCT[1]).read_bytes())["refresh"]["providers"]["cdec_snow_sensor"]
    interrupted = (source.get("failure_reason") or "").startswith("CDEC response directive is unknown")
    require(bool(marker) == interrupted, "Component marker differs from candidate outcome")
    if not marker:
        if not prepare:
            _, state = GitRecord(lambda method, path: get(path)).read()
            public_state(state)
            require(not (state["state"] in ("owned", "unresolved") and state["owner"]["run"] == run_id),
                    "Unclosed current SWE component")
        return
    owner = dict(feed="swe", run=run_id, attempt=1, job=prep["id"], source=env["GITHUB_SHA"])
    while True:
        state = verify_component(get, env, owner, marker)
        if state is not None:
            require(product_binding(root, Path(env["GITHUB_WORKSPACE"])) == state["component"]["receipt"]["products"],
                    "Partial product differs from authenticated files")
            return
        require(prepare and clock.monotonic() < limit, "Component accounting unconfirmed")
        clock.sleep(3)


def unclaimed_demand(store, owner, build, spent, rows):
    """A request names its only possible claim parent. Never infer this from an empty meter."""
    from cdec_live import verify_rules
    from cdec_live_jobs import READY_DIGEST, marker, recovery_job_log, verify_artifact

    signals = [a for a in rows if a["id"] != spent["id"]]
    require(len(signals) <= 1, "Conflicting CDEC signals")
    if signals:
        signal, = signals
        parent = oid(signal["name"].rsplit("-", 1)[-1])
        verify_artifact(signal, marker(owner, parent), owner)
        issued = utc(signal["created_at"])
    else:
        # Demand lasts one day, while the immutable debit lasts 35. Bind the
        # uploader's finalization to this attempt, job, step and exact bytes.
        log = recovery_job_log(owner["job"]).decode("utf-8-sig")
        lines = [line for line in log.splitlines() if not line.partition(" ")[2].startswith("::debug::")]
        matches = [i for i, line in enumerate(lines) if " Artifact cdec-ready-" in line
                   and " successfully finalized." in line]
        require(len(matches) == 1, "Missing or ambiguous CDEC demand")
        i = matches[0]
        stamp, _, message = lines[i].partition(" ")
        match = re.fullmatch(r"Artifact (cdec-ready-[0-9a-f-]+) successfully finalized\. Artifact ID [1-9][0-9]*", message)
        end = f"Artifact {spent['name']} successfully finalized. Artifact ID {spent['id']}"
        require(match and i >= 2
                and lines[i-2].partition(" ")[2] == "SHA256 digest of uploaded artifact is " + READY_DIGEST
                and lines[i-1].partition(" ")[2] == "Finalizing artifact upload"
                and any(line.partition(" ")[2] == end for line in lines[i+1:])
                and "SWE_HTTP reserve CDEC" not in log, "Unbound CDEC demand log")
        parent = oid(match[1].rsplit("-", 1)[-1])
        require(match[1] == marker(owner, parent), "Wrong CDEC demand owner or rule")
        issued = utc(stamp)
    require(utc(build["started_at"]) <= issued <= utc(spent["created_at"]), "CDEC demand outside build")

    api = store.api
    verify_rules(api, int(os.environ["CDEC_RULESET_ID"]), os.environ["CDEC_RULESET_VERSION"])
    _, prior = store.read_commit(parent)
    can_claim(prior, int(issued))
    available_evidence(store, parent, prior, None,
                       lambda who, ticket: recorded_outcome(api, os.environ, who, ticket),
                       os.environ.get("SWE410_RELEASE"))
    # The collector accepts ONLY an exact direct child. A later clear alone
    # cannot exclude a lost claim acknowledgement or interrupted accounting.
    tip = store.tip()
    if tip != parent:
        comparison = api("GET", f"compare/{parent}...{tip}?per_page=100")
        commits = comparison["commits"]
        require(comparison["status"] == "ahead" and comparison["merge_base_commit"]["sha"] == parent
                and 0 < len(commits) == comparison["ahead_by"] <= 100 and commits[-1]["sha"] == tip,
                "Incomplete CDEC demand ancestry")
        cursor = parent
        for child in commits:
            require([p["sha"] for p in child["parents"]] == [cursor], "Nonlinear CDEC demand ancestry")
            cursor = oid(child["sha"])
        commit, claim = store.read_commit(commits[0]["sha"])
        require([p["sha"] for p in commit["parents"]] == [parent]
                and public_state(claim)["state"] == "owned" and claim["owner"]["run"] != owner["run"],
                "Possible CDEC ownership despite missing ticket")
    require(store.tip() == tip, "CDEC history changed during refusal verification")


def spent_failure(run, prep, pub, get, *, download=None, now=None):
    owner = dict(feed="swe", run=run["id"], attempt=run["run_attempt"],
                 job=prep["id"], source=run["head_sha"])
    validate_owner(owner)
    require(run["run_attempt"] == 1 and prep["conclusion"] == run["conclusion"] == "failure"
            and pub["conclusion"] == "skipped" and not pub["steps"]
            and outcomes(prep, CANDIDATE_STEPS) == list(zip(CANDIDATE_STEPS, ("failure","skipped","skipped"))),
            "Unresolved SWE failed acquisition spending")
    api = lambda method, path: get(path)
    store = GitRecord(api)
    now = int(datetime.now(timezone.utc).timestamp()) if now is None else now
    if owner == SWE410_OWNER:
        require(run["run_number"] == 410 and incident_graph([prep,pub]) == SWE410_GRAPH,
                "Unbound SWE410 terminal evidence")
        child = oid(os.environ.get("SWE410_RELEASE"))
        incident_release(store, child)
        tip, current = store.read()
        protected_descendant(get, child, tip)
        reconciled_tip(store, tip, current, child, api, now)
        return  # Previously charged; the retrospective decision is not a new generation.

    rows = complete(get(f"actions/runs/{run['id']}/artifacts?per_page=100"), "artifacts")
    receipts = [a for a in rows if a["name"].startswith("swe-spent-")]
    require(len(receipts) == 1, "Missing or conflicting SWE failure receipt")
    artifact, = receipts
    meta = artifact["workflow_run"]
    build, = [s for s in prep["steps"] if s["name"] == BUILD]
    require(artifact["name"] == spend_name(owner) and artifact["expired"] is False
            and 0 < artifact["size_in_bytes"] <= 65536 and meta["id"] == owner["run"]
            and meta["head_branch"] == "main" and meta["head_sha"] == owner["source"]
            and meta["repository_id"] == meta["head_repository_id"] == REPO_ID
            and utc(build["started_at"]) <= utc(artifact["created_at"]) <= utc(build["completed_at"]),
            "Unbound SWE failure artifact")
    raw = (download or artifact_bytes)(artifact["id"])
    require(len(raw) == artifact["size_in_bytes"] and
            artifact["digest"] == "sha256:" + hashlib.sha256(raw).hexdigest(), "Wrong SWE failure digest")
    rec = json.loads(raw)
    require(encode(rec) == raw and set(rec) == {"version","owner","exit","transfers","control_refused",
            "accounting_error","ticket","disposition"} and type(rec["version"]) is int and rec["version"] == 1
            and rec["owner"] == owner and type(rec["exit"]) is int and 0 < rec["exit"] < 128
            and type(rec["control_refused"]) is bool and rec["accounting_error"] is False,
            "Incomplete SWE failure receipt")
    validate_owner(rec["owner"])
    transfers = rec["transfers"]
    counts, _, _ = spend_totals(transfers)
    require(sum(counts.values()) > 0, "Unproved SWE acquisition spending")
    _, decisions = standing_bindings(os.environ.get("SWE_CLEARANCE", ""))
    spent_digest = hashlib.sha256(raw).hexdigest()
    cdec_unknown = False
    active_hold = None
    for provider, _, status, kind, hold, headers_complete in transfers:
        if hold == "unknown" and not headers_complete and kind != "no_measurement" and status == 0:
            if provider == "NRCS":
                require("nrcs=" + spent_digest in decisions, "Unresolved SWE provider directive: NRCS")
            else:
                cdec_unknown = True
        elif provider == "CDEC" and headers_complete and status not in (401, 403) and not 300 <= status < 400 and (
                hold == "indefinite" or (type(hold) is int and hold > now)):
            require(active_hold is None and rec["disposition"] == "hold", "Unbound active CDEC directive")
            active_hold = (status, None if hold == "indefinite" else hold)
        else:
            require(status not in (401, 403) and not 300 <= status < 400 and (hold == "none" or (type(hold) is int and hold <= now)),
                    "Unresolved SWE provider directive")
    ticket = rec["ticket"]
    if ticket is None:
        require(counts["CDEC"] == 0 and rec["disposition"] is None, "Missing CDEC ownership evidence")
        if rec["control_refused"]:
            from cdec_live_jobs import SWE_BEFORE_BUILD, TERMINAL_PREFIX
            before = [s for s in prep["steps"] if s["number"] < build["number"]]
            terminal = [s for s in prep["steps"] if s["name"].startswith(TERMINAL_PREFIX)]
            require([s["name"] for s in before] == list(SWE_BEFORE_BUILD)
                    and all(s["conclusion"] == "success" for s in before) and len(terminal) == 1
                    and terminal[0]["number"] == build["number"] + 1
                    and terminal[0]["name"] == TERMINAL_PREFIX and terminal[0]["conclusion"] == "skipped"
                    and all(row[2:] == [200, "ok", "none", True] for row in transfers),
                    "Unconfirmed pre-ownership SWE refusal")
            unclaimed_demand(store, owner, build, artifact, rows)
        else:
            require(not any(a["name"].startswith(("cdec-ready-", "cdec-end-")) for a in rows),
                    "Conflicting no-ticket SWE evidence")
        return
    ticket = oid(ticket)
    if rec["disposition"] is None:
        # A failed child with no ordinary end marker needs its own authenticated
        # accounting child and explicit subsequent controller resolution.
        tip, current = store.read()
        if current["state"] == "unresolved" and cdec_unknown:
            # Recognize the charge while keeping CDEC inaccessible. The build
            # supervisor must independently authenticate this same restrictive state.
            child, value = store.read_commit(tip)
            _, original = store.read_commit(ticket)
            require(value == current == dict(scope=CLEAR["scope"], state="unresolved", owner=owner,
                                             ticket=ticket, spent_sha256=spent_digest)
                    and [p["sha"] for p in child["parents"]] == [ticket]
                    and original == dict(CLEAR, state="owned", owner=owner),
                    "Unbound retained CDEC restriction")
            return
        comparison = get(f"compare/{ticket}...{tip}?per_page=2")
        commits = comparison["commits"]
        require(comparison["status"] == "ahead" and comparison["merge_base_commit"]["sha"] == ticket
                and len(commits) == 2, "Unresolved CDEC failure ticket")
        blocked, child = (oid(c["sha"]) for c in commits)
        first, restriction = store.read_commit(blocked)
        require([p["sha"] for p in first["parents"]] == [ticket] and restriction == {
            "scope": CLEAR["scope"], "state":"unresolved", "owner":owner, "ticket":ticket,
            "spent_sha256":spent_digest}, "Unbound failed SWE accounting")
        second, state = store.read_commit(child)
        verify_reviewed_child(store, child, second, state, blocked, restriction)
        reconciled_tip(store, tip, current, child, api, now)
        return
    require(not cdec_unknown, "Unresolved SWE provider directive: CDEC")
    phase = phase_receipt(api, "swe", owner, ticket, prep)
    require(phase is not None and phase[1] == "phase_complete", "Missing CDEC terminal signal")
    state = json.loads(phase[0])["record"]
    require(state["state"] == rec["disposition"], "Unconfirmed CDEC terminal state")
    tip, current = store.read()
    comparison = get(f"compare/{ticket}...{tip}?per_page=1")
    require(comparison["status"] == "ahead" and comparison["merge_base_commit"]["sha"] == ticket
            and len(comparison["commits"]) == 1, "Missing durable CDEC terminal")
    commit, value = store.read_commit(comparison["commits"][0]["sha"])
    _, owned = store.read_commit(ticket)
    require([p["sha"] for p in commit["parents"]] == [ticket] and value == state and
            owned == dict(state="owned",scope=CLEAR["scope"],owner=owner), "Wrong durable CDEC outcome")
    if active_hold is not None:
        require(tip == commit["sha"] and current == value and value["state"] == "hold"
                and value["owner"] == owner and (value["http_status"], value["until"]) == active_hold,
                "Changed active CDEC restriction")
        return
    can_claim(value, now)
    reconciled_tip(store, tip, current, commit["sha"], api, now)


def debit(window, stamp, prep, usage, physical):
    # No provider timestamps are inferred. The authenticated build interval
    # conservatively counts on BOTH civil days if it straddles midnight.
    require(window not in usage, "Duplicate SWE slot spending")
    builds = [s for s in prep["steps"] if s["name"] == BUILD]
    require(len(builds) == 1 and all(isinstance(builds[0].get(k), str)
            for k in ("started_at", "completed_at")), "Incomplete SWE spending interval")
    start, end = (datetime.fromtimestamp(utc(builds[0][k]), timezone.utc)
                  for k in ("started_at", "completed_at"))
    require(stamp <= start <= end and start < window.release
            and end - start < timedelta(days=1), "Unbound SWE spending interval")
    for day in {t.astimezone(PACIFIC).date() for t in (start, end)}:
        physical[day] = physical.get(day, 0) + 1
        require(physical[day] <= 2, "Excess physical SWE starts")
    usage[window] = "slot_spent"
    return end.astimezone(PACIFIC).date()


def standing_rows(get):
    page = get(f"actions/workflows/{SWE_ID}/runs?per_page=100")
    rows = sorted(page["workflow_runs"], key=lambda r: r["run_number"], reverse=True)
    require(rows and len({r["id"] for r in rows}) == len(rows) == min(100, page["total_count"])
            and len({r["run_number"] for r in rows}) == len(rows), "Incomplete standing inventory")
    return rows


def terminal_stamp(run, expected, latest, head):
    stamp = created_at(run)
    require(run["run_number"] == expected and stamp <= latest and run["workflow_id"] == SWE_ID
            and run["head_branch"] == "main" and run["run_attempt"] == 1
            and run["status"] == "completed", "Unreconciled standing history")
    git("merge-base", "--is-ancestor", run["head_sha"], head)
    require(run["event"] in ("schedule", "workflow_dispatch") and run["path"] == WORKFLOW
            and run["repository"]["id"] == run["head_repository"]["id"] == REPO_ID,
            "Untrusted SWE history")
    return stamp


def terminal_jobs(run, get, head):
    prep, pub = completed_jobs(run, get)
    for job in (prep, pub):
        numbers = [step["number"] for step in job["steps"]]
        require(all(type(n) is int and n > 0 for n in numbers)
                and numbers == sorted(set(numbers))
                and all(step["status"] == "completed" for step in job["steps"]),
                "Incomplete SWE terminal steps")
    if prep["conclusion"] == "skipped" and run["event"] == "workflow_dispatch":
        import pages_release_record as pages
        import snow_pillow_publisher as snow
        pages.verify_certification(Path.cwd(), snow, run, prep, pub, get, head)
        return prep, pub, True
    if skipped_acquisition(run, prep, pub):
        artifacts = complete(get(f"actions/runs/{run['id']}/artifacts?per_page=100"), "artifacts")
        require(not artifacts, "Conflicting evidence for previous unspent SWE run")
        return prep, pub, True
    return prep, pub, False


def zero_binding(history, day, generation, head, get, before, *, incumbent=None):
    """Bind only the settled prefix. Never count successor runs as part of this proof."""
    midnight = datetime.combine(day, time.min, PACIFIC).astimezone(timezone.utc)
    anchor = history[0]
    finished = datetime.fromtimestamp(utc(anchor["updated_at"]), PACIFIC)
    require(finished.date() == day and finished.timestamp() <= before.timestamp(),
            "Wrong SWE transition day or overlapping anchor")
    latest = before
    evidence = []
    usage, physical = {}, {}
    reviewed = None
    if incumbent:
        _, reviewed, _, settled = checkpoint_fields(incumbent)
    for index, run in enumerate(history):
        stamp = terminal_stamp(run, anchor["run_number"] - index, latest, head)
        latest = stamp
        end = utc(run["updated_at"])
        require(utc(run["created_at"]) <= end <= before.timestamp()
                and run["conclusion"] in ("success", "failure", "skipped"),
                "Incomplete SWE transition history")
        row = [run[k] for k in ("id", "run_number", "head_sha", "event", "created_at",
                               "updated_at", "conclusion")]
        evidence.append(row)
        window = opportunity(stamp)
        # debit() requires start before release and duration under 24 elapsed
        # hours. Reach a consecutive older slot beyond even that bound, not
        # merely the first run completed yesterday (jobs can finish out of order).
        if window.release + timedelta(days=1) <= midnight:
            require(end < midnight.timestamp(), "Overlapping SWE history boundary")
            return "zero-v1-" + hashlib.sha256(encode([str(day), generation, evidence])).hexdigest()

        # At issuance, authenticate the incumbent suffix and its already settled
        # source separately. A prior zero proof already pinned its exact prefix.
        # On replay every historical commit is bound by the installed digest.
        if incumbent and run["id"] == settled:
            reviewed = run["head_sha"] if len(incumbent.split("/")) == 5 else None
        if reviewed:
            git("diff", "--quiet", reviewed, run["head_sha"], "--", *SOURCE)
        git("diff", "--quiet", head, run["head_sha"], "--", WORKFLOW)
        prep, pub, skipped = terminal_jobs(run, get, head)
        row.extend([prep["id"], pub["id"], skipped])
        if skipped:
            require(not any(s["name"].startswith("CDEC terminal ") and s["conclusion"] == "success"
                            for s in prep["steps"]), "Conflicting SWE terminal marker")
        else:
            # Even a failed reservation with no measured bytes spends the slot.
            require(debit(window, stamp, prep, usage, physical) < day and window.day < day,
                    "SWE transition day already charged")
            build, = [step for step in prep["steps"] if step["name"] == BUILD]
            require(build["conclusion"] in ("success", "failure") and utc(build["completed_at"]) <= end,
                    "Conflicting SWE build evidence")
            row.extend([build[k] for k in ("started_at", "completed_at", "conclusion")])
    raise ValueError("Incomplete SWE transition interval")


def standing_generation(source, bootstrap, anchor_id, first, current, get, phase, *,
                        release_head=None, checked=None, settlement_rows=None):
    """Reconcile backwards to the most recent delivery authenticated by this authority."""
    base, _ = standing_bindings(os.environ["SWE_CLEARANCE"])
    rows = settlement_rows if release_head and settlement_rows is not None else standing_rows(get)
    if rows[0]["id"] != current["id"] and phase != "publish":
        newer = [r for r in rows if r["run_number"] > current["run_number"]]
        require(release_head is None and newer and all(
            waiting_for_swe_lock(r, get, source) for r in newer), "Incomplete or superseded standing opportunity")
    rows = [row for row in rows if row["run_number"] <= current["run_number"]]
    require(rows and rows[0]["id"] == current["id"], "Missing current standing run")
    for key in ("run_number", "head_sha", "head_branch", "run_attempt", "status", "event", "workflow_id", "created_at"):
        require(rows[0][key] == current[key], "Inconsistent current SWE run")
    # A release review includes the latest terminal event and any publication
    # it made after its event checkout. Production phases examine prior events.
    head = release_head or current["head_sha"]
    live_product = product_commit(head)
    git("merge-base", "--is-ancestor", bootstrap, live_product)
    history = rows if release_head else rows[1:]
    expected = current["run_number"] if release_head else current["run_number"] - 1
    latest = created_at(current)
    window = opportunity(latest)
    # The execution date can restrict a grant, never create or reassign one.
    physical_day = (checked or latest).astimezone(PACIFIC).date()
    digest = hashlib.sha256(base.encode()).hexdigest()
    usage, physical = {}, {}
    generation = live_product

    def result():
        decision = usage.get(window)
        if not decision and not release_head and physical.get(physical_day, 0) >= 2:
            decision = "physical_limit"
        return generation, decision
    for index, run in enumerate(history):
        stamp = terminal_stamp(run, expected, latest, head)
        expected -= 1
        if run["id"] == anchor_id:
            if len(base.split("/")) == 6:
                # The first successor must have been created after the entire
                # fence drained. A second review may have no successor yet.
                before = datetime.now(timezone.utc) if release_head and index == 0 else latest
                proof = zero_binding(history[index:], first, bootstrap, source, get, before)
                require(base.endswith("/" + proof), "Changed SWE transition evidence")
            else:
                finished = datetime.fromtimestamp(utc(run["updated_at"]), PACIFIC)
                require(stamp <= finished and finished.date() < first, "Wrong settled SWE checkpoint")
            require(live_product == bootstrap and product_commit(bootstrap) == bootstrap
                    and run["conclusion"] in ("success", "failure", "skipped"),
                    "Wrong settled SWE checkpoint")
            return result()
        latest = stamp
        require(not git("diff", "--name-only", source, run["head_sha"], "--", *SOURCE),
                "Unreviewed post-checkpoint SWE execution")
        git("merge-base", "--is-ancestor", source, run["head_sha"])
        prep, pub, skipped = terminal_jobs(run, get, head)
        if skipped:
            continue
        previous_slot = opportunity(stamp)
        require(previous_slot.day >= first, "Pre-term SWE spending")
        last_date = debit(previous_slot, stamp, prep, usage, physical)
        from cdec_live_jobs import component_marker
        marker = component_marker(prep)
        component = None
        if marker:
            owner = dict(feed="swe", run=run["id"], attempt=1, job=prep["id"], source=run["head_sha"])
            component = verify_component(get, dict(os.environ, GITHUB_SHA=source), owner, marker)
            require(component is not None, "Unsettled partial component")
        if run["conclusion"] == "failure" or (component is not None and run["conclusion"] == "cancelled"):
            if component is None:
                spent_failure(run, prep, pub, get)
            else:
                actual = outcomes(prep, CANDIDATE_STEPS)
                require([name for name, _ in actual] == list(CANDIDATE_STEPS) and actual[0][1] == "success"
                        and all(v in ("success","skipped","failure","cancelled") for _, v in actual[1:])
                        and (actual[1][1] == "success" or actual[2][1] == "skipped")
                        and ((pub["conclusion"] == "skipped" and not pub["steps"])
                             or (pub["conclusion"] in ("failure","cancelled")
                                 and prep["conclusion"] == "success" and actual[2][1] == "success"))
                        and product_commit(run["head_sha"]) == live_product, "Partial publication outcome uncertain")
            continue
        require(run["conclusion"] == prep["conclusion"] == pub["conclusion"] == "success"
                and outcomes(prep, CANDIDATE_STEPS) == [(name, "success") for name in CANDIDATE_STEPS],
                "Unreconciled SWE spending")
        retention_step = f"Retain SWE generation {live_product}-{digest}-{previous_slot.key}"
        publish = ("Verify SWE term and predecessor before publication",
                   "Reconcile and publish Snow Pillow candidate onto current main",
                   "Read back the published generation", retention_step)
        require(outcomes(pub, publish) == [(name, "success") for name in publish],
                "Incomplete SWE publication readback")
        # A publisher no-op retains the generation and consumes the slot.
        previous = product_commit(run["head_sha"])
        if previous != live_product:
            require(len(git("show", "-s", "--format=%P", live_product).split()) == 1, "Unexpected SWE publication parents")
        verify_successor(previous, live_product, run["id"], run["head_sha"], run["run_attempt"])
        if previous != live_product:
            usage[previous_slot] = "already_delivered"
        # Include earlier starts on the same physical day, even behind a
        # successful publication. Roll only behind a verified older receipt.
        if last_date < physical_day and previous_slot < window:
            return result()
        live_product = previous
    raise ValueError("No authenticated delivery in bounded SWE history")


def predecessor(source, prior, head, day, spent=False, *, requested=None):
    git("fetch", "--quiet", "--no-tags", "origin", "refs/heads/main")
    live = git("rev-parse", "FETCH_HEAD")
    for rev in (source, prior, head):
        git("merge-base", "--is-ancestor", rev, live)
    git("merge-base", "--is-ancestor", source, head)
    git("merge-base", "--is-ancestor", prior, head)
    git("diff", "--quiet", source, live, "--", *SOURCE)
    git("diff", "--quiet", head, live, "--", *SOURCE, *PRODUCT)
    require(product_commit(live) == product_commit(prior), "Wrong live SWE predecessor")
    git("diff", "--quiet", prior, live, "--", *PRODUCT)
    git("diff", "--quiet", head, "--", *SOURCE, *PRODUCT)
    cutoffs = set()
    for path in (PRODUCT[1], PRODUCT[3]):
        summary = json.loads(Path(path).read_text())
        cutoff = date.fromisoformat(summary["fetch_end_date"])
        cutoffs.add(cutoff)
        # October 1 AM verifies the retained prior WY solely for a no-spend
        # deferral. Every provider-capable phase still requires the current WY.
        deferred = (day.month, day.day) == (10, 1) and requested == day - timedelta(days=1)
        require(summary["current_water_year"] == cutoff.year + (cutoff.month >= 10)
                and (deferred or summary["current_water_year"] == day.year + (day.month >= 10))
                and (cutoff < day or (spent and cutoff == day)),
                "Duplicate, stale or unsupported SWE source day")
    require(len(cutoffs) == 1, "Inconsistent SWE predecessor fetch dates")
    if requested is not None:
        require(next(iter(cutoffs)) <= requested, "Predecessor later than requested SWE cutoff")


def check_enabled(get):
    require(get(f"actions/workflows/{SWE_ID}")["state"] == "active", "SWE authority revoked")


def review_checkpoint(get, *, same_day=False):
    """Propose a boundary from the installed authority and authenticated terminal state."""
    def fenced():
        return get(f"actions/workflows/{SWE_ID}")["state"] == "disabled_manually"

    require(not same_day or fenced(), "Fence SWE before same-day settlement")
    live = oid(get("git/ref/heads/main")["object"]["sha"])
    policy = get("actions/variables/SWE_PROVIDER_CLEARANCE")["value"]
    base, _ = standing_bindings(policy)
    first, source, bootstrap, anchor = checkpoint_fields(base)
    git("merge-base", "--is-ancestor", oid(source), live)
    git("diff", "--quiet", source, live, "--", *SOURCE)
    latest_path = f"actions/workflows/{SWE_ID}/runs?per_page=1"
    latest, = get(latest_path)["workflow_runs"]
    require(latest["status"] == "completed" and latest["run_attempt"] == 1
            and latest["path"] == WORKFLOW and latest["workflow_id"] == SWE_ID
            and latest["repository"]["id"] == latest["head_repository"]["id"] == REPO_ID
            and latest["head_branch"] == "main" and latest["event"] in ("schedule", "workflow_dispatch"),
            "SWE transition still active")
    config = json.loads(get("actions/variables/CDEC_LIVE_CONTROL")["value"])
    require(get("actions/variables/SCAN_PROVIDER_HOLD")["value"] == "false"
            and not config.get("swe_recovery") and not config.get("swe410_apply"),
            "Provider restriction or controller recovery active")
    # The CLI is an isolated read-only process. Bind the outgoing verifier to
    # the incumbent source and decisions, regardless of the proposed release.
    os.environ.update(SWE_CLEARANCE=policy, GITHUB_SHA=live,
                      CDEC_RULESET_ID=str(config["ruleset_id"]), CDEC_RULESET_VERSION=config["ruleset_updated_at"],
                      SWE410_RELEASE=config.get("swe410_release", ""),
                      CDEC_COMPLETIONS=json.dumps(config.get("completions", {})),
                      CDEC_QA_WORKFLOW_ID=str(config["accepted_proof_workflow"]),
                      CDEC_ACCEPTED_PROOF_RUN=str(config["accepted_proof_run"]),
                      CDEC_ACCEPTED_PROOF_SOURCE=config["accepted_proof_source"])
    api = lambda method, path: get(path)
    store = GitRecord(api)
    tip, state = store.read()
    can_claim(state, int(datetime.now(timezone.utc).timestamp()))
    available_evidence(store, tip, state, config["root"],
                       lambda owner, ticket: recorded_outcome(api, os.environ, owner, ticket),
                       config.get("swe410_release"))
    rows = standing_rows(get) if same_day else None
    generation, spent = standing_generation(source, bootstrap, anchor, first, latest, get, "settle",
                                            release_head=live, settlement_rows=rows)
    completed = datetime.fromtimestamp(utc(latest["updated_at"]), PACIFIC).date()
    transition = {}
    if same_day:
        require(rows[0] == latest, "SWE transition history moved")
        proof = zero_binding(rows, completed, generation, live, get, datetime.now(timezone.utc),
                             incumbent=base)
        transition = dict(zero_binding=proof)
    require(get("git/ref/heads/main")["object"]["sha"] == live and store.tip() == tip
            and get("actions/variables/SWE_PROVIDER_CLEARANCE")["value"] == policy
            and json.loads(get("actions/variables/CDEC_LIVE_CONTROL")["value"]) == config
            and get("actions/variables/SCAN_PROVIDER_HOLD")["value"] == "false"
            and get(latest_path)["workflow_runs"] == [latest],
            "SWE release boundary moved")
    if same_day:
        require(standing_rows(get) == rows and fenced() and datetime.now(PACIFIC).date() == completed,
                "SWE transition history, fence or day changed")
    return dict(through_run=latest["id"], through_number=latest["run_number"], last_good=generation,
                latest_slot=opportunity(created_at(latest)).key,
                slot_spent=None if latest["id"] == anchor else bool(spent),
                protected_tip=tip, incumbent_source=source,
                earliest_first_day=str(completed if same_day else completed + timedelta(days=1)),
                **transition)


def report(message):
    print(message)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        try:
            with open(path, "a") as out:
                print(message, file=out)
        except OSError:
            print("SWE summary file unavailable. See step log.")


def report_start(env, run, created, checked, first, window, decision):
    if run["event"] == "schedule":
        route = f"Native schedule (`{env['SWE_CRON']}`)"
    elif env.get("SWE_SLOT"):
        route = f"Trigger-app dispatch (supplied `{window.key}`)"
    else:
        route = "Manual dispatch"
    started = run.get("run_started_at")
    if not isinstance(started, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", started):
        started = "unavailable"
    reason = {
        "acquire": "Eligible for setup. Acquisition and publication are pending.",
        "not_yet_active": f"This opportunity precedes the first authorized Pacific day ({first}).",
        "slot_spent": "Already charged. Spending alone does not establish delivery.",
        "already_delivered": "An earlier run delivered this slot.",
        "physical_limit": "The Pacific day's acquisition limit is spent.",
        "water_year_deferred": "Deferred at the water-year boundary.",
        "slot_deferred": "The native cron belongs to a different period. No slot transfer.",
        "too_late": "Missed the start window. More than 80 minutes must remain.",
    }[decision]
    if decision != "acquire":
        reason += " No acquisition attempted. Publication skipped. **No new delivery.**"
    report(f"### SWE {window.key} (Pacific) · {decision}\n\n"
           f"{route} · Query cutoff {window.cutoff}  \n"
           f"Created {created.astimezone(timezone.utc):%FT%TZ} · Run started {started} · "
           f"Checked {checked:%FT%TZ} · Release by {window.release:%FT%TZ}\n\n{reason}")


def report_readback(previous, commit, verified_record):
    if previous == commit:
        report("SWE acquisition attempted. Publisher retained the generation. **No new delivery.**")
        return
    detail = "Provider refreshes not independently established."
    if verified_record:
        # Only the already verified local publication, never the event checkout or a candidate.
        try:
            providers = json.loads(git("show", commit + ":docs/data/snow_pillow_release.json"))["provider_state"]["providers"]
            detail = " · ".join(f"{label} {providers[key]['publication_action']} "
                                f"({providers[key]['included_state']['observation_date']})"
                                for label, key in (("SNOTEL-SWE", "nrcs_snotel"), ("CDEC-SWE", "cdec_snow_sensor")))
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            pass  # Optional detail cannot change the verified receipt.
    report("SWE acquisition attempted. New main publication verified. " + detail)


def main(phase):
    env = os.environ
    head = env["GITHUB_SHA"]
    require(git("rev-parse", "HEAD") == head, "Checkout differs from event")
    if phase == "component":
        check_component_files(Path(env["RUNNER_TEMP"]) / "snow-pillow-build-root", env, github, prepare=True)
        return
    if phase == "receipt":
        git("fetch", "--quiet", "--no-tags", "origin", "refs/heads/main")
        commit = product_commit("FETCH_HEAD")
        previous = env["SWE_PREDECESSOR_GENERATION"]
        verified = verify_successor(previous, commit, env["GITHUB_RUN_ID"], head, int(env["GITHUB_RUN_ATTEMPT"]))
        (Path(env["RUNNER_TEMP"]) / "swe-generation.txt").write_text(commit + "\n")
        with open(env["GITHUB_OUTPUT"], "a") as out:
            base, _ = standing_bindings(env["SWE_CLEARANCE"])
            checkpoint_fields(base)
            label = commit + "-" + hashlib.sha256(base.encode()).hexdigest() + "-" + env["SWE_CHECKED_SLOT"]
            print("receipt_step=Retain SWE generation " + label, file=out)
            print("generation=" + label, file=out)
        report_readback(previous, commit, verified)
        return
    run_id = int(env["GITHUB_RUN_ID"])
    current = github(f"actions/runs/{run_id}")
    require(current["id"] == run_id and current["workflow_id"] == SWE_ID and
            current["head_sha"] == head and current["head_branch"] == "main" and
            current["event"] == env["GITHUB_EVENT_NAME"] and current["run_attempt"] == 1
            and current["status"] == "in_progress",
            "Unbound SWE run")
    created = created_at(current)
    checked = datetime.now(timezone.utc)
    source, prior, anchor_id, first, window = slot(env, checked, created, current.get("actor"))
    prior, spent = standing_generation(source, prior, anchor_id, first, current, github, phase, checked=checked)
    cutoff = window.cutoff
    predecessor(source, prior, head, window.day, spent, requested=cutoff)
    # Matching yesterday's provisional query end is NOT a morning debit.
    # A late native cron may only wake its own period, never the next.
    if spent:
        decision = spent
    elif window.day < first:
        decision = "not_yet_active"
    elif (window.day.month, window.day.day, window.period) in ((9, 30, "PM"), (10, 1, "AM")):
        decision = "water_year_deferred"
    elif current["event"] == "schedule" and env["SWE_CRON"] != (AM_CRON if window.period == "AM" else PM_CRON):
        decision = "slot_deferred"
    else:
        decision = "acquire"

    if phase != "start":
        require(decision == "acquire", f"SWE {phase} refused: {decision}")
        require_headroom(window, phase, datetime.now(timezone.utc))
    if phase == "acquire":
        check_shared_activity(current, github, source, window)
        # The supervisor authenticates a provider-local hold immediately before
        # starting the child. An owned or unclassified record still stops preparation.
        _, state = GitRecord(lambda method, path: github(path)).read()
        if public_state(state)["state"] not in ("hold", "unresolved"):
            can_claim(state, int(datetime.now(timezone.utc).timestamp()))
    elif phase == "publish":
        candidate = Path(env["RUNNER_TEMP"]) / "snow-pillow-candidate" / "candidate"
        for path in (PRODUCT[1], PRODUCT[3]):
            summary = json.loads((candidate / path).read_text())
            require(summary["fetch_end_date"] == cutoff.isoformat(),
                    "SWE candidate fetch cutoff differs from admitted slot")
        check_component_files(candidate, env, github)
    check_enabled(github)
    final = datetime.now(timezone.utc)
    if phase == "start":
        if decision == "acquire" and not has_headroom(window, phase, final):
            decision = "too_late"
        with open(env["GITHUB_OUTPUT"], "a") as out:
            print(f"decision={decision}", file=out)
        report_start(env, current, created, final, first, window, decision)
        return
    require_headroom(window, phase, final)
    if phase == "acquire":
        with open(env["GITHUB_ENV"], "a") as out:
            print(f"SNOW_PILLOW_FETCH_END_DATE={cutoff}", file=out)
    elif phase == "publish":
        with open(env["GITHUB_ENV"], "a") as out:
            print(f"SWE_PREDECESSOR_GENERATION={prior}", file=out)
            print(f"SWE_CHECKED_SLOT={window.key}", file=out)


if __name__ == "__main__":
    if sys.argv[1:] in (["review-checkpoint"], ["review-checkpoint", "--same-day"]):
        print(json.dumps(review_checkpoint(github, same_day=len(sys.argv) == 3), indent=2))
    else:
        main(sys.argv[1])
