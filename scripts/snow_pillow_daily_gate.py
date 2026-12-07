"""Admit one bounded SWE acquisition for an eligible Pacific source day."""
from datetime import date, datetime, time, timedelta, timezone
from itertools import product
from pathlib import Path
from zoneinfo import ZoneInfo
import hashlib
import json
import os
import re
import subprocess
import sys

from cdec_backoff import CLEAR, validate_owner
from cdec_live import REPO_ID, can_claim
from cdec_live_jobs import (SWE410_GRAPH, SWE410_OWNER, available_evidence, incident_graph,
                            incident_release, phase_receipt, recorded_outcome, spend_name, utc,
                            PREVIOUS_SPEND_SOURCE, PR102_SOURCE, PR104_SOURCE, verify_reviewed_child)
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
          "scripts/snow_pillow_publisher.py", "scripts/main_publisher.py",
          "data/input/snow_pillow_station_index.csv", "data/input/snow_pillow_swe_normal_medians.csv")
PRODUCT = tuple("docs/data/snow_pillow_" + suffix for suffix in
                ("latest.geojson", "latest_summary.json", "current_wy_trace.csv", "current_wy_trace_summary.json"))


PACIFIC = ZoneInfo("America/Los_Angeles")
SWE_ID = 288862661
BUILD = "Build isolated Snow Pillow candidate"
RECEIPT = "snow-pillow-generation-"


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


def fetch_cutoff(created, standing):
    # Before the ordinary afternoon opportunity, use the last completed
    # Pacific day. Later arrivals keep the existing provider query window.
    day = created.astimezone(PACIFIC).date()
    if standing and created < datetime.combine(day, time(22, 20), timezone.utc):
        return day - timedelta(days=1)
    return day


def standing_bindings(raw):
    # A separate owner decision may resolve only unknown NRCS rows of this exact
    # ledger. These custody bindings do not change the calendar/product authority.
    base, *items = raw.split(";")
    require(not items or base.startswith("standing/"), "Invalid historical decisions")
    require(len(items) <= 32 and len(set(items)) == len(items)
            and all(re.fullmatch(r"(?:nrcs|archive406|anchor_policy)=[0-9a-f]{64}", i) for i in items),
            "Invalid historical decisions")
    require(sum(i.startswith("anchor_policy=") for i in items) <= 1, "Ambiguous predecessor policy")
    return base, set(items)


def settled_term(base):
    return base.startswith("standing/") and base.rsplit("/", 1)[-1].startswith("after-")


def slot(env, now, phase, created):
    retention = env.get("GITHUB_RETENTION_DAYS", "")
    require(re.fullmatch(r"[1-9][0-9]{0,3}", retention) and int(retention) >= 35,
            "Repository receipt retention below 35 days or unknown")
    base, _ = standing_bindings(env.get("SWE_CLEARANCE", ""))
    fields = base.split("/")
    standing = fields[0] == "standing"
    if standing:
        _, first, source, prior, anchor = fields
        if settled_term(base):
            anchor = anchor.removeprefix("after-")
            event = env["GITHUB_EVENT_NAME"]
        else:
            event = "schedule"
        last = None
    else:
        event, first, last, source, prior, anchor = fields
    crons = {"20 22 * * *", "47 23 * * *"} if standing else {"20 22 * * *"}
    require(event == env["GITHUB_EVENT_NAME"] and event in {"schedule", "workflow_dispatch"}
            and (event != "schedule" or env["SWE_CRON"] in crons)
            and env["GITHUB_REPOSITORY"] == "dbo99/brim-live-data-feeds"
            and env["GITHUB_REF"] == "refs/heads/main"
            and env["GITHUB_WORKFLOW_REF"] == f'dbo99/brim-live-data-feeds/{WORKFLOW}@refs/heads/main'
            and env["GITHUB_RUN_ATTEMPT"] == "1" and env.get("NRCS_HOLD") == "false",
            "Uncleared SWE event")
    require(all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (source, prior)), "Invalid term pins")
    require(re.fullmatch("[1-9][0-9]{0,19}", anchor), "Invalid historical SWE run ID")
    first = date.fromisoformat(first)
    day = created.astimezone(PACIFIC).date()
    last = day if standing else date.fromisoformat(last)
    require(first <= day <= last and (standing or (last-first).days < 28)
            and first.year + (first.month >= 10) == last.year + (last.month >= 10)
            and (standing or event == "schedule" or first == last), "Outside finite SWE term")
    release = datetime.combine(day + timedelta(days=1), time.min, PACIFIC)
    target = datetime.combine(day, time(22, 20), timezone.utc)
    require(created <= now, "SWE event creation in the future")
    require(standing or target <= created, "Finite SWE slot before nominal trigger")
    require(now + timedelta(minutes={
        "start": 80, "acquire": 50, "publish": 20
    }[phase]) < release, f"Insufficient SWE {phase} headroom before Pacific midnight")
    return source, prior, int(anchor), first, day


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


def nonconflict(run_id, get, source=None):
    seen = set()
    states = ("queued", "in_progress", "requested", "waiting", "pending")
    for workflow, status in product(sorted(SHARED), states):
        path = f"actions/workflows/{workflow}/runs?per_page=100&status={status}"
        for run in complete(get(path), "workflow_runs"):
            require(run["workflow_id"] == workflow and run["status"] == status
                    and run["id"] not in seen, "Inconsistent shared workflow inventory")
            seen.add(run["id"])
            if run["id"] == run_id or controlled_reservoir(run, source):
                continue
            if status != "in_progress" and queued_under_lock(run, source):
                continue
            # Unknown workflow versions need positive job-level release evidence.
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
                    "Competing or unknown provider preparation")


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


def verify_successor(previous, commit, run_id):
    if previous == commit:
        return  # A successful publisher may retain its unchanged canonical product.
    require(product_commit(commit + "^") == previous and
            git("show", "-s", "--format=%s", commit) ==
            f"Update snow pillow SWE latest feed (run {run_id})", "Wrong SWE publication")
    changed = git("diff", "--name-only", commit + "^", commit).splitlines()
    require(changed and set(changed) <= set(PRODUCT), "Unexpected SWE publication paths")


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


def skipped_acquisition(run, prep, pub, *, standing=False):
    if pub["conclusion"] != "skipped" or pub["steps"]:
        return False
    if prep["conclusion"] == "skipped" and not prep["steps"]:
        return run["conclusion"] == "skipped" or (standing and run["conclusion"] == "success")
    possible = ("failure", "success") if standing else ("failure",)
    return (prep["conclusion"] == run["conclusion"] and run["conclusion"] in possible
            and outcomes(prep, CANDIDATE_STEPS) == [(name, "skipped") for name in CANDIDATE_STEPS])


def generation_label(run, get, *, custody=None):
    artifacts = complete(get(f"actions/runs/{run['id']}/artifacts?per_page=100"), "artifacts")
    receipts = [a for a in artifacts if a["name"].startswith(RECEIPT)]
    if custody:
        product, graph = custody
        original = "64e0a2b90f70bad8c989d2e36ccaebd86415916f13e53cb4991fb805f90654bf"
        expiry = "2026-12-08T03:38:55Z"
        witness = dict(run=run["id"], source=run["head_sha"], product=product, graph=graph,
                       artifact=15344723946, archive_sha256=original,
                       blobs={p: git("rev-parse", product + ":" + p) for p in PRODUCT})
        binding = hashlib.sha256(encode(witness)).hexdigest()
        require(binding == "d9abd39ec5fe1b48f2d1c997980ec06446685b2212dcec7d8e1c4fb913d6e2a5"
                and run["event"] == "schedule", "Wrong original SWE406 readback")
        if receipts:
            require(len(receipts) == 1 and receipts[0]["id"] == witness["artifact"]
                    and receipts[0]["name"] == RECEIPT + product and receipts[0]["size_in_bytes"] == 191
                    and receipts[0]["digest"] == "sha256:" + original and receipts[0]["expires_at"] == expiry
                    and receipts[0]["workflow_run"] == dict(id=run["id"], repository_id=REPO_ID,
                        head_repository_id=REPO_ID, head_branch="main", head_sha=run["head_sha"]),
                    "Conflicting hosted SWE406 receipt")
        if datetime.now(timezone.utc).timestamp() >= utc(expiry):
            _, decisions = standing_bindings(os.environ["SWE_CLEARANCE"])
            require("archive406=" + binding in decisions, "Original SWE406 receipt expired; custody rebind required")
            return product
    require(len(receipts) == 1 and receipts[0]["expired"] is False, "Missing SWE publication readback receipt or receipt expired")
    return receipts[0]["name"][len(RECEIPT):]


def generation(source, prior, history, current, anchor, get):
    git("merge-base", "--is-ancestor", prior, current["head_sha"])
    prior = product_commit(prior)
    seen_days = set()
    require(anchor["workflow_id"] == SWE_ID and anchor["head_branch"] == "main"
            and anchor["status"] == "completed" and anchor["run_attempt"] == 1
            and created_at(anchor) < created_at(current),
            "Unreviewed SWE anchor")
    ordered = sorted(history, key=lambda r: r["run_number"])
    require(ordered and ordered[0]["id"] == anchor["id"] and ordered[-1]["id"] == current["id"]
            and all(b["run_number"] == a["run_number"] + 1 and created_at(a) <= created_at(b)
                    for a, b in zip(ordered, ordered[1:]))
            and all(row[k] == detail[k] for row,detail in ((ordered[0],anchor),(ordered[-1],current))
                    for k in ("workflow_id","head_branch","head_sha","created_at","run_number","run_attempt","status")),
            "Incomplete SWE history")
    for run in ordered[1:-1]:
        require(run["workflow_id"] == SWE_ID and run["head_branch"] == "main"
                and run["run_attempt"] == 1 and run["status"] == "completed"
                and run["run_number"] < current["run_number"], "Unresolved SWE run")
        prior_day = created_at(run).astimezone(PACIFIC).date()
        require(run["event"] == "schedule" and prior_day not in seen_days
                and prior_day < created_at(current).astimezone(PACIFIC).date(), "SWE day already acquired or attempted")
        seen_days.add(prior_day)
        git("diff", "--quiet", source, run["head_sha"], "--", *SOURCE)
        prep, pub = completed_jobs(run, get)
        if skipped_acquisition(run, prep, pub):
            continue
        require(outcomes(prep, (BUILD,)) == [(BUILD, "success")]
                and run["conclusion"] == prep["conclusion"] == pub["conclusion"] == "success",
                "Unreconciled SWE spending")
        commit = generation_label(run, get)
        require(re.fullmatch("[0-9a-f]{40}", commit), "Invalid SWE generation")
        git("merge-base", "--is-ancestor", prior, commit)
        verify_successor(prior, commit, run["id"])
        prior = commit
    return prior


# The previous reviewed closure is usable only for a proved pre-spend refusal
# or the exact independently dispositioned December 4 incident.
PR96 = "205a4931c12d1a24605a9ea0dad608722a0c4100"
OLD_GATE = "7f2a8ede117f8754b43ff9c91c7381c7bda69433"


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
    for provider, _, status, kind, hold, headers_complete in transfers:
        if hold == "unknown" and not headers_complete and kind != "no_measurement" and status == 0:
            if provider == "NRCS":
                require("nrcs=" + spent_digest in decisions, "Unresolved SWE provider directive: NRCS")
            else:
                cdec_unknown = True
        else:
            require(status not in (401, 403) and not 300 <= status < 400 and (hold == "none" or (type(hold) is int and hold <= now)),
                    "Unresolved SWE provider directive")
    ticket = rec["ticket"]
    if ticket is None:
        require(counts["CDEC"] == 0 and rec["disposition"] is None and not rec["control_refused"],
                "Missing CDEC ownership evidence")
        return
    ticket = oid(ticket)
    if rec["disposition"] is None:
        # A failed child with no ordinary end marker needs its own authenticated
        # accounting child and explicit subsequent controller resolution.
        tip, current = store.read()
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
    can_claim(value, now)
    reconciled_tip(store, tip, current, commit["sha"], api, now)


def standing_generation(source, bootstrap, anchor_id, first, current, get, phase, *, release_head=None):
    """Reconcile backwards to the most recent delivery authenticated by this authority."""
    page = get(f"actions/workflows/{SWE_ID}/runs?per_page=100")
    rows = sorted(page["workflow_runs"], key=lambda r: r["run_number"], reverse=True)
    base, bindings = standing_bindings(os.environ["SWE_CLEARANCE"])
    settled = settled_term(base)
    require(rows and len({r["id"] for r in rows}) == len(rows) == min(100, page["total_count"])
            and len({r["run_number"] for r in rows}) == len(rows), "Incomplete standing inventory")
    if rows[0]["id"] != current["id"] and phase != "publish":
        newer = [r for r in rows if r["run_number"] > current["run_number"]]
        require(settled and release_head is None and newer and all(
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
    day = latest.astimezone(PACIFIC).date()
    digest = hashlib.sha256(base.encode()).hexdigest()
    anchor_policy = next((i.split("=")[1] for i in bindings if i.startswith("anchor_policy=")), None)
    spent_days = set()
    for run in history:
        stamp = created_at(run)
        require(run["run_number"] == expected and stamp <= latest and run["workflow_id"] == SWE_ID
                and run["head_branch"] == "main" and run["run_attempt"] == 1
                and run["status"] == "completed", "Unreconciled standing history")
        expected -= 1
        latest = stamp
        git("merge-base", "--is-ancestor", run["head_sha"], head)
        bootstrap_run = run["id"] == anchor_id
        if settled:
            require(run["event"] in ("schedule", "workflow_dispatch") and run["path"] == WORKFLOW
                    and run["repository"]["id"] == run["head_repository"]["id"] == REPO_ID,
                    "Untrusted SWE history")
            if bootstrap_run:
                require(stamp.astimezone(PACIFIC).date() < first and live_product == bootstrap
                        and product_commit(bootstrap) == bootstrap
                        and run["conclusion"] in ("success", "failure", "skipped"),
                        "Wrong settled SWE checkpoint")
                return live_product, day in spent_days
        prior_closure = historical_gate = prior_recorder = pr102_history = False
        if settled:
            # Only events after the release settlement need interpretation.
            require(not git("diff", "--name-only", source, run["head_sha"], "--", *SOURCE),
                    "Unreviewed post-checkpoint SWE execution")
        elif bootstrap_run:
            require(stamp.astimezone(PACIFIC).date() < first and live_product == bootstrap,
                    "Wrong SWE bootstrap predecessor")
            git("diff", "--quiet", bootstrap, run["head_sha"], "--", *SOURCE)
        else:
            require(run["event"] == "schedule", "Unexpected intervening manual acquisition")
            # Authenticate a historical closure before interpreting its job steps.
            changed = git("diff", "--name-only", source, run["head_sha"], "--", *SOURCE)
            gate_path = "scripts/snow_pillow_daily_gate.py"
            if changed:
                # A known PR96 (or PR95 gate-only) source may be interpreted
                # only after its terminal job boundary has been verified below.
                if stamp.astimezone(PACIFIC).date() < first and not git(
                        "diff","--name-only",bootstrap,run["head_sha"],"--",*SOURCE):
                    prior_closure = True
                else:
                    delta = git("diff","--name-only",PR96,run["head_sha"],"--",*SOURCE)
                    prior_closure = not delta
                    historical_gate = (delta == gate_path and
                        git("rev-parse",run["head_sha"] + ":" + gate_path) == OLD_GATE)
                    if not prior_closure and not historical_gate:
                        prior_recorder = not git("diff","--name-only",PREVIOUS_SPEND_SOURCE,run["head_sha"],"--",*SOURCE)
                        if not prior_recorder:
                            pr102_history = not git("diff", "--name-only", PR102_SOURCE,
                                                    run["head_sha"], "--", *SOURCE)
                        prior_closure = prior_recorder or pr102_history
                    require(prior_closure or historical_gate, "Unreviewed intervening SWE source")
        prep, pub = completed_jobs(run, get)
        for job in (prep, pub):
            numbers = [step["number"] for step in job["steps"]]
            require(all(type(n) is int and n > 0 for n in numbers)
                    and numbers == sorted(set(numbers))
                    and all(step["status"] == "completed" for step in job["steps"]),
                    "Incomplete SWE terminal steps")
        if historical_gate:
            # Only a terminal initial-gate refusal under the previous release
            # can bridge the guard change. Every downstream spend step skipped.
            boundary = ("Refuse an expired or unbound slot before setup",
                        "Check finite slot and shared provider activity",
                        "Bind the isolated CDEC supervisor", *CANDIDATE_STEPS)
            require(run["conclusion"] == "failure" and
                    skipped_acquisition(run, prep, pub) and
                    outcomes(prep, boundary) == [(boundary[0], "failure")] +
                    [(name, "skipped") for name in boundary[1:]],
                    "Unproved pre-acquisition refusal under previous SWE gate")
            continue
        if not bootstrap_run and skipped_acquisition(run, prep, pub, standing=True):
            if pr102_history or settled:
                artifacts = complete(get(f"actions/runs/{run['id']}/artifacts?per_page=100"), "artifacts")
                require(not artifacts, "Conflicting evidence for previous unspent SWE run")
            continue
        if settled:
            require(stamp.astimezone(PACIFIC).date() >= first, "Pre-term SWE spending")
        if not bootstrap_run and run["conclusion"] == "failure":
            require(not prior_closure or prior_recorder or pr102_history or run["id"] == SWE410_OWNER["run"], "Unreviewed failure supervisor")
            spent_failure(run, prep, pub, get)
            failed_day = stamp.astimezone(PACIFIC).date()
            require(failed_day not in spent_days, "Duplicate failed SWE spending")
            spent_days.add(failed_day)
            continue
        require(not prior_closure, "Unbound historical SWE delivery")
        require(run["conclusion"] == prep["conclusion"] == pub["conclusion"] == "success"
                and outcomes(prep, CANDIDATE_STEPS) == [(name, "success") for name in CANDIDATE_STEPS],
                "Unreconciled SWE spending")
        retention_step = ("Retain SWE generation " + live_product + "-" + digest if settled else
                          "Retain the verified generation for successor admission")
        publish = ("Verify SWE term and predecessor before publication",
                   "Reconcile and publish Snow Pillow candidate onto current main",
                   "Read back the published generation", retention_step)
        require(outcomes(pub, publish) == [(name, "success") for name in publish],
                "Incomplete SWE publication readback")
        if not settled:
            label = live_product if bootstrap_run else live_product + "-" + digest
            proof = ((bootstrap, incident_graph([prep, pub])) if bootstrap_run and run["id"] == 46347446766 else None)
            if bootstrap_run and anchor_policy:
                # A reviewed standing-to-standing source release may name the exact
                # prior authority that produced this already pinned run and generation.
                require(proof is None and run["event"] == "schedule", "Wrong standing predecessor")
                label = live_product + "-" + anchor_policy
            actual_label = generation_label(run, get, custody=proof) if proof else generation_label(run, get)
            require(actual_label == label, "Unbound SWE generation receipt")
        # A no-op may retain the exact event predecessor and still consumed its day.
        previous = product_commit(run["head_sha"])
        if previous != live_product:
            require(len(git("show", "-s", "--format=%P", live_product).split()) == 1, "Unexpected SWE publication parents")
        verify_successor(previous, live_product, run["id"])
        delivered_day = stamp.astimezone(PACIFIC).date()
        require(delivered_day not in spent_days, "Conflicting SWE spending and delivery")
        return live_product, day in spent_days or delivered_day == day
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
        require(summary["current_water_year"] == day.year + (day.month >= 10)
                and (cutoff < day or (spent and cutoff == day)),
                "Duplicate, stale or unsupported SWE source day")
    require(len(cutoffs) == 1, "Inconsistent SWE predecessor fetch dates")
    return requested is not None and requested in cutoffs


def check_enabled(get):
    require(get(f"actions/workflows/{SWE_ID}")["state"] == "active", "SWE authority revoked")


def review_checkpoint(get):
    """Propose a boundary from the installed authority and authenticated terminal state."""
    live = oid(get("git/ref/heads/main")["object"]["sha"])
    policy = get("actions/variables/SWE_PROVIDER_CLEARANCE")["value"]
    base, _ = standing_bindings(policy)
    kind, first, source, bootstrap, anchor = base.split("/")
    require(kind == "standing", "No standing SWE authority to settle")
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
                      SWE410_RELEASE=config.get("swe410_release", ""),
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
    generation, spent = standing_generation(source, oid(bootstrap), int(anchor.removeprefix("after-")),
                                            date.fromisoformat(first), latest, get, "settle", release_head=live)
    require(get("git/ref/heads/main")["object"]["sha"] == live and store.tip() == tip
            and get("actions/variables/SWE_PROVIDER_CLEARANCE")["value"] == policy
            and json.loads(get("actions/variables/CDEC_LIVE_CONTROL")["value"]) == config
            and get("actions/variables/SCAN_PROVIDER_HOLD")["value"] == "false"
            and get(latest_path)["workflow_runs"] == [latest],
            "SWE release boundary moved")
    return dict(through_run=latest["id"], through_number=latest["run_number"], last_good=generation,
                budget_day_spent=None if settled_term(base) and latest["id"] == int(anchor[6:]) else spent,
                protected_tip=tip, incumbent_source=source,
                earliest_first_day=str(created_at(latest).astimezone(PACIFIC).date() + timedelta(days=1)))


def main(phase):
    env = os.environ
    head = env["GITHUB_SHA"]
    require(git("rev-parse", "HEAD") == head, "Checkout differs from event")
    if phase == "receipt":
        git("fetch", "--quiet", "--no-tags", "origin", "refs/heads/main")
        commit = product_commit("FETCH_HEAD")
        verify_successor(env["SWE_PREDECESSOR_GENERATION"], commit, env["GITHUB_RUN_ID"])
        (Path(env["RUNNER_TEMP"]) / "swe-generation.txt").write_text(commit + "\n")
        with open(env["GITHUB_OUTPUT"], "a") as out:
            label = commit
            if env.get("SWE_CLEARANCE", "").startswith("standing/"):
                label += "-" + hashlib.sha256(standing_bindings(env["SWE_CLEARANCE"])[0].encode()).hexdigest()
            if settled_term(standing_bindings(env.get("SWE_CLEARANCE", ""))[0]):
                print("receipt_step=Retain SWE generation " + label, file=out)
            print("generation=" + label, file=out)
        return
    run_id = int(env["GITHUB_RUN_ID"])
    current = github(f"actions/runs/{run_id}")
    require(current["id"] == run_id and current["workflow_id"] == SWE_ID and
            current["head_sha"] == head and current["head_branch"] == "main" and
            current["event"] == env["GITHUB_EVENT_NAME"] and current["run_attempt"] == 1
            and current["status"] == "in_progress",
            "Unbound SWE run")
    created = created_at(current)
    source, prior, anchor_id, first, budget_day = slot(env, datetime.now(timezone.utc), phase, created)
    spent = False
    if env["SWE_CLEARANCE"].startswith("standing/"):
        prior, spent = standing_generation(source, prior, anchor_id, first, current, github, phase)
    else:
        anchor = github(f"actions/runs/{anchor_id}")
        require(anchor["id"] == anchor_id and created_at(anchor).astimezone(PACIFIC).date() < first,
                "Wrong SWE anchor or overlapping operating term")
        start = created_at(anchor).astimezone(timezone.utc)
        rows = complete(github(f"actions/workflows/{SWE_ID}/runs?"
                               f"created=%3E%3D{start:%Y-%m-%dT%H:%M:%SZ}&per_page=100"), "workflow_runs")
        rows = [row for row in rows if row["run_number"] >= anchor["run_number"]]
        prior = generation(source, prior, rows, current, anchor, github)
    cutoff = fetch_cutoff(created, env["SWE_CLEARANCE"].startswith("standing/"))
    require(cutoff.year + (cutoff.month >= 10) == budget_day.year + (budget_day.month >= 10),
            "Fetch cutoff outside current SWE water year")
    covered = predecessor(source, prior, head, budget_day, spent, requested=cutoff)
    if spent or covered:
        require(phase == "start", "SWE source day already spent")
        check_enabled(github)
        with open(env["GITHUB_OUTPUT"], "a") as out:
            print("already_spent=true", file=out)
        return
    if phase == "acquire":
        nonconflict(run_id, github, source)
        if settled_term(standing_bindings(env["SWE_CLEARANCE"])[0]):
            # Refuse a known blocked combined acquisition before its first NRCS GET.
            # The controller still authenticates and atomically claims the actual CDEC transfer.
            _, state = GitRecord(lambda method, path: github(path)).read()
            can_claim(state, int(datetime.now(timezone.utc).timestamp()))
        with open(env["GITHUB_ENV"], "a") as out:
            print(f"SNOW_PILLOW_FETCH_END_DATE={cutoff}", file=out)
    if phase == "publish":
        candidate = Path(env["RUNNER_TEMP"]) / "snow-pillow-candidate" / "candidate"
        for path in (PRODUCT[1], PRODUCT[3]):
            summary = json.loads((candidate / path).read_text())
            require(summary["fetch_end_date"] == cutoff.isoformat(),
                    "SWE candidate fetch cutoff differs from admitted slot")
        with open(env["GITHUB_ENV"], "a") as out:
            print(f"SWE_PREDECESSOR_GENERATION={prior}", file=out)
    check_enabled(github)
    slot(env, datetime.now(timezone.utc), phase, created)


if __name__ == "__main__":
    if sys.argv[1:] == ["review-checkpoint"]:
        print(json.dumps(review_checkpoint(github), indent=2))
    else:
        main(sys.argv[1])
