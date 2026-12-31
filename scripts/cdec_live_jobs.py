"""Hosted-boundary commands for the separate read-only preparation and trusted Live jobs."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

from cdec_backoff import CLEAR, Hold, check, validate_owner
from cdec_live import (REPO, REPO_ID, CollectorRecord, PublicGitRecord,
                       claim_waiting, finish_owned, public_state, verify_rules)
from cdec_record import GitRecord, LiveAPI, encode, oid
from cdec_supervise import run_collector

PATHS = {
    "swe": ".github/workflows/build-snow-pillow-latest.yml",
    "reservoir": ".github/workflows/build-cdec-reservoir-feed.yml",
    "proof": ".github/workflows/qualify-cdec-live-offline.yml",
}
WORKFLOW_IDS = {"swe": 288862661, "reservoir": 281942719}
READY_MAX_AGE = 60


def utc(stamp):
    value = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    check(value.utcoffset() == timezone.utc.utcoffset(value), "Missing trusted UTC")
    return value.timestamp()


def event_context(env):
    kind = env["CDEC_WORKFLOW"]
    path = PATHS[kind]
    check(env["GITHUB_ACTIONS"] == "true" and env["GITHUB_REPOSITORY"] == REPO
          and env["GITHUB_REPOSITORY_ID"] == str(REPO_ID) and env["GITHUB_REF"] == "refs/heads/main"
          and env["GITHUB_WORKFLOW_REF"] == REPO + "/" + path + "@refs/heads/main"
          and env["GITHUB_REF_TYPE"] == "branch" and env["GITHUB_RUN_ATTEMPT"] == "1"
          and env["GITHUB_EVENT_NAME"] in ("schedule", "workflow_dispatch"), "Unauthorized Live event")
    source = oid(env["GITHUB_SHA"])
    check(env["GITHUB_WORKFLOW_SHA"] == source, "Workflow source mismatch")
    run_id = int(env["GITHUB_RUN_ID"])
    check(run_id > 0, "Unbound run")
    if kind == "proof":
        check(env["GITHUB_EVENT_NAME"] == "workflow_dispatch" and source == oid(env["CDEC_QA_SOURCE"]),
              "Unapproved qualification source")
    return kind, source, run_id


def checked_attempt(api, env, terminal=False):
    kind, source, run_id = event_context(env)
    base = f"actions/runs/{run_id}/attempts/1"
    run = api("GET", base)
    check(run["repository"]["id"] == REPO_ID and run["head_repository"]["id"] == REPO_ID
          and run["id"] == run_id and run["run_attempt"] == 1 and run["head_sha"] == source
          and run["path"] == PATHS[kind] and run["head_branch"] == "main"
          and run["event"] == env["GITHUB_EVENT_NAME"] and run["status"] in (("queued", "pending", "waiting", "requested", "in_progress", "completed") if terminal else ("in_progress",)),
          "Unauthenticated or closed run")
    if kind == "proof":
        check(str(run["workflow_id"]) == env["CDEC_QA_WORKFLOW_ID"]
              and str(run["run_number"]) == env["CDEC_QA_RUN_NUMBER"]
              and time.time() < utc(env["CDEC_QA_END"]), "Proof registration or window mismatch")
    else:
        check(run["workflow_id"] == WORKFLOW_IDS[kind], "Unexpected workflow identity")
    page = api("GET", base + "/jobs?per_page=100")
    rows = page["jobs"]
    check(page["total_count"] == len(rows) == len({j["id"] for j in rows})
          and len({j["name"] for j in rows}) == len(rows)
          and all(j["name"] in ("prepare-candidate", "publish-to-main") for j in rows)
          and all(j["run_id"] == run_id and j["run_attempt"] == 1 and j["head_sha"] == source for j in rows),
          "Incomplete or conflicting job inventory")
    matches = [j for j in rows if j["name"] == "prepare-candidate"]
    check(len(matches) <= 1, "Duplicate preparation job")
    if matches and matches[0].get("status") == "in_progress":
        check(all(j["name"] == "prepare-candidate" or j["status"] in ("queued","pending","waiting")
                  for j in rows), "Another same-run job could impersonate the collector")
    return matches[0] if matches else None


def owner_for(env, job):
    kind, source, run_id = event_context(env)
    owner = dict(feed="swe" if kind == "proof" else kind, run=run_id, attempt=1, job=job["id"], source=source)
    validate_owner(owner)
    return owner


def marker(owner, expected, rule=""):
    suffix = "-" + hashlib.sha256(rule.encode()).hexdigest() if rule else ""
    return f"cdec-ready-{owner['run']}-{owner['attempt']}-{owner['job']}-{oid(expected)}{suffix}"


def demand(api, owner, expected, job, now, rule=""):
    """The marker only requests a claim. It cannot clear or modify an owned record."""
    name = marker(owner, expected, rule)
    page = api("GET", f"actions/runs/{owner['run']}/artifacts?per_page=100&name={name}")
    rows = page["artifacts"]
    check(page["total_count"] == len(rows) <= 1, "Ambiguous demand")
    if not rows:
        return False
    row = rows[0]
    verify_artifact(row, name, owner)
    check(utc(job["started_at"]) <= utc(row["created_at"]) <= now
          and now - utc(row["created_at"]) < READY_MAX_AGE, "Expired or unbound demand")
    return utc(row["created_at"]) + READY_MAX_AGE


def verify_artifact(row, name, owner):
    r = row["workflow_run"]
    check(row["name"] == name and row["expired"] is False and row["size_in_bytes"] == 6
          and row["digest"] == "sha256:" + READY_DIGEST and r["id"] == owner["run"]
          and r["repository_id"] == REPO_ID and r["head_repository_id"] == REPO_ID
          and r["head_branch"] == "main" and r["head_sha"] == owner["source"],
          "Unbound immutable signal")


READY_DIGEST = hashlib.sha256(b"READY\n").hexdigest()


def receive_reads(api):
    """Share immutable objects within one job. Never reuse refs, jobs, rules or signals."""
    from functools import lru_cache

    @lru_cache(maxsize=48)
    def immutable(path):
        return api("GET", path)

    def request(method, path, *args):
        if method == "GET" and not args and re.fullmatch(r"git/(commits|trees|blobs)/[0-9a-f]{40}", path):
            return immutable(path)
        return api(method, path, *args)

    return request


def writer_store(env, before_ref_update=None, *, receive=False):
    api = LiveAPI(env["GH_TOKEN"], writer=True)
    if receive:
        api = receive_reads(api)

    def prepared(record):
        if before_ref_update is not None:
            before_ref_update(api)
        print("CDEC prepared " + encode(record).decode().strip(), flush=True)

    store = PublicGitRecord(api, int(env["CDEC_RULESET_ID"]), env["CDEC_RULESET_VERSION"],
                            qualification=env["CDEC_MODE"] == "proof",
                            prepared=prepared)
    verify_rules(api, store.ruleset_id, store.rule_time)
    return api, store


def output(name, value):
    check(isinstance(value, str) and "\n" not in value and "\r" not in value, "Invalid job output")
    try:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as f:
            f.write(name + "=" + value + "\n")
    except (KeyError, OSError) as exc:
        if name == "recovered":
            raise Hold("Recovery output unavailable") from exc
        raise


def prepare_store(env, send_signal, save_terminal):
    check(env["GITHUB_JOB"] == "prepare-candidate", "Unexpected prepare job")
    receive = env["CDEC_WORKFLOW"] == "swe" and bool(env.get("CDEC_RECEIVE_RULE"))
    api = LiveAPI(env["GH_TOKEN"], recovery_reader=receive)
    if receive:
        api = receive_reads(api)
    job = checked_attempt(api, env)
    check(job and job["status"] == "in_progress", "Prepare job is not active")
    owner = owner_for(env, job)
    store = CollectorRecord(GitRecord(api), owner, lambda tip: send_signal(
        marker(owner, tip, store.receive_rule)), save_terminal, authenticator(api, env))
    return owner, store


def upload_ready(name, env, data=b"READY\n", days=1):
    # Invoke the same official uploader distribution as the workflow. Its
    # runtime artifact capability is confined to the read-only JS action parent.
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, name)
        path.write_bytes(data)
        action_env = {k: env[k] for k in ("PATH","HOME","RUNNER_TEMP","RUNNER_ENVIRONMENT",
                      "GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT","GITHUB_REPOSITORY","GITHUB_WORKSPACE",
                      "ACTIONS_RUNTIME_TOKEN","ACTIONS_RESULTS_URL") if k in env}
        action_env.update({"INPUT_PATH":str(path), "INPUT_ARCHIVE":"false", "INPUT_OVERWRITE":"false",
                           "INPUT_INCLUDE-HIDDEN-FILES":"false",
                           "INPUT_RETENTION-DAYS":str(days), "INPUT_IF-NO-FILES-FOUND":"error"})
        subprocess.run([env["CDEC_NODE"],env["CDEC_UPLOADER"]],env=action_env,check=True,timeout=45)


def spend_name(owner):
    return f"swe-spent-{owner['run']}-{owner['attempt']}-{owner['job']}"


def retain_failed_swe(env, store, session, rc):
    # A completed, observed CDEC phase may use its ordinary supervisor signal.
    # An unfinished request, failed exchange or ambiguous ledger keeps the claim.
    observed = [row for row in session.spend if row[0] == "CDEC"]
    if (store.ticket and not session.closed and not session.failed and not session.accounting_error
            and not getattr(store, "closed", False) and session.pending is None and observed
            and all(row[4] == "none" and ((row[5] and row[2] >= 200 and not 300 <= row[2] < 400
                    and row[2] not in (401, 403, 429)) or
                    (not row[5] and row[2] == 0 and row[3] in ("curl_error_couldnt_connect",
                     "curl_error_couldnt_resolve_host"))) for row in observed)):
        try:
            session.handle({"op": "finish"})
        except Exception:
            # The authenticated receipt must survive a failed terminal handshake.
            # The absence of confirmed disposition keeps subsequent admission closed.
            session.failed = True
    record = dict(version=1, owner=session.owner, exit=rc, transfers=session.spend,
                  control_refused=session.failed, accounting_error=session.accounting_error,
                  ticket=store.ticket, disposition=getattr(store,"final",None))
    upload_ready(spend_name(session.owner), env, encode(record), days=35)


def product_binding(root, predecessor):
    from snow_pillow_daily_gate import PRODUCT
    from snow_pillow_publisher import validate_product
    product = validate_product(root)
    check(product.actions == {"nrcs_snotel":"refreshed", "cdec_snow_sensor":"carried_forward"}
          and product.summary["refresh"]["providers"]["cdec_snow_sensor"]["failure_reason"].startswith(
              "CDEC response directive is unknown"), "Wrong component publication outcome")
    prior = validate_product(predecessor)
    check(product.provider_states["cdec_snow_sensor"] == prior.provider_states["cdec_snow_sensor"],
          "Partial candidate changed carried CDEC observations")
    return [hashlib.sha256((root / path).read_bytes()).hexdigest() for path in PRODUCT]


def close_component(env, store, session, root):
    from cdec_live import component_receipt
    check(session.component_interrupted and session.pending and session.ticket == store.ticket and not (
        session.failed or session.closed or session.accounting_error or session.finished or store.closed),
        "Unclosed or ambiguous SWE metering")
    owner, ticket = session.owner, store.ticket
    try:
        receipt = dict(version=2, owner=owner, ticket=ticket, transfers=session.spend,
                       products=product_binding(root, Path(env["GITHUB_WORKSPACE"])))
        component_receipt(receipt, owner, ticket)
    except Exception:
        retain_failed_swe(env, store, session, 74)
        raise
    raw = encode(receipt)
    digest = hashlib.sha256(raw).hexdigest()
    upload_ready(spend_name(owner), env, raw, days=35)
    output("marker", f"component {ticket} {digest}")


SWE_BEFORE_BUILD = ("Set up job", "Check out exact source event", "Refuse an expired or unbound slot before setup",
              "Prefer Canonical Ubuntu APT mirror with Azure fallback", "Set up R", "Install Linux system libraries",
              "Install R package dependencies", "Prepare isolated Snow Pillow build root",
              "Check finite slot and shared provider activity", "Bind the isolated CDEC supervisor")


def component_marker(job):
    prefix = "CDEC terminal component "
    markers = [s for s in job["steps"] if s["name"].startswith(prefix)]
    if not markers:
        return None
    check(len(markers) == 1, "Ambiguous component marker")
    marker, = markers
    if marker["status"] != "completed" or marker["conclusion"] != "success":
        return None
    builds = [s for s in job["steps"] if s["name"] == BUILD["swe"]]
    match = re.fullmatch(r"([0-9a-f]{40}) ([0-9a-f]{64})", marker["name"][len(prefix):])
    check(match and len(builds) == 1 and builds[0]["status"] == "completed"
          and builds[0]["conclusion"] == "success" and marker["number"] == builds[0]["number"] + 1,
          "Unbound component close")
    prefix_steps = [s for s in job["steps"] if s["number"] < builds[0]["number"]]
    numbers = [s["number"] for s in job["steps"]]
    check(numbers == sorted(set(numbers)) and [s["name"] for s in prefix_steps] == list(SWE_BEFORE_BUILD)
          and all(s["status"] == "completed" and s["conclusion"] == "success" for s in prefix_steps),
          "Unexpected authenticated SWE preparation")
    return match.groups()


def component_jobs(api, env, owner, *, readback=False):
    from snow_pillow_daily_gate import SOURCE
    run_id, source = owner["run"], owner["source"]
    base = f"actions/runs/{run_id}/attempts/1"
    run = api("GET", base)
    check(run["workflow_id"] == WORKFLOW_IDS["swe"] and run["path"] == PATHS["swe"]
          and run["id"] == run_id and run["run_attempt"] == owner["attempt"] == 1
          and run["head_branch"] == "main" and run["head_sha"] == source
          and run["repository"]["id"] == run["head_repository"]["id"] == REPO_ID
          and run["event"] in ("schedule","workflow_dispatch"), "Unbound component producer")
    if source != env["GITHUB_SHA"]:
        # A retained historical child may still restrict CDEC. Never authorize
        # creation of a new accounting child under a superseded source.
        previous = (PR128_SOURCE, PR124_SOURCE, PR123_SOURCE) if readback and run["status"] == "completed" else ()
        check(reviewed_terminal_source(api, source, env["GITHUB_SHA"], SOURCE, releases=previous),
              "Unreviewed component source")
    page = api("GET", base + "/jobs?per_page=100")
    jobs = page["jobs"]
    check(len(jobs) == page["total_count"] == len({j["name"] for j in jobs})
          and {j["name"] for j in jobs} <= {"prepare-candidate","publish-to-main"}
          and all(j["run_id"] == run_id and j["run_attempt"] == 1 and j["head_sha"] == source
                  for j in jobs), "Unbound component jobs")
    prep, = [j for j in jobs if j["name"] == "prepare-candidate"]
    check(prep["id"] == owner["job"], "Wrong component job")
    return run, prep, jobs


def account_component(store, env, owner, ticket, digest, job, download=None):
    from cdec_live import component_receipt
    run, prep, _ = component_jobs(store.api, env, owner)
    check(prep["id"] == job["id"] and component_marker(prep) == (ticket, digest), "Changed component marker")
    tip, prior = store.read()
    _, claimed = store.read_commit(ticket)
    check(claimed == dict(CLEAR, state="owned", owner=owner), "Wrong component owner")
    page = store.api("GET", f"actions/runs/{owner['run']}/artifacts?per_page=100")
    rows = page["artifacts"]
    check(len(rows) == page["total_count"] == len({a["id"] for a in rows}), "Incomplete component inventory")
    row, = [a for a in rows if a["name"] == spend_name(owner)]
    check(not any(a["name"].startswith(end_prefix(owner)) for a in rows), "Conflicting component terminal")
    wr = row["workflow_run"]
    build, = [s for s in prep["steps"] if s["name"] == BUILD["swe"]]
    check(wr["id"] == owner["run"] and wr["repository_id"] == wr["head_repository_id"] == REPO_ID
          and wr["head_sha"] == owner["source"] and wr["head_branch"] == "main" and row["expired"] is False
          and type(row["id"]) is int and row["id"] > 0 and 0 < row["size_in_bytes"] <= 32000
          and utc(build["started_at"]) <= utc(row["created_at"]) <= utc(build["completed_at"])
          and row["digest"] == "sha256:" + digest, "Unbound component spend artifact")
    raw = (download or recovery_bytes)(f"actions/artifacts/{row['id']}/zip", row["size_in_bytes"])
    receipt = json.loads(raw)
    check(raw == encode(receipt) and len(raw) == row["size_in_bytes"] and hashlib.sha256(raw).hexdigest() == digest,
          "Changed component ledger")
    component_receipt(receipt, owner, ticket)
    state = dict(CLEAR, state="unresolved", owner=owner, ticket=ticket, spent_sha256=digest,
                 component=dict(receipt=receipt, artifact=row["id"], controller=int(env["GITHUB_RUN_ID"])))
    public_state(state)
    if tip != ticket:
        commit, actual = store.read_commit(tip)
        check(prior == actual == state and [p["sha"] for p in commit["parents"]] == [ticket]
              and store.tip() == tip, "Conflicting component accounting")
        return tip
    return store.replace(ticket, state)


def verify_component_child(store, child, env, *, recovery=False):
    """Independently authenticate durable custody, original producer and narrow writer attestation."""
    commit, state = store.read_commit(child)
    public_state(state)
    owner, ticket = state["owner"], state["ticket"]
    check(state["state"] == "unresolved" and [p["sha"] for p in commit["parents"]] == [ticket]
          and store.read_commit(ticket)[1] == dict(CLEAR, state="owned", owner=owner),
          "Wrong component ancestry")
    _, prep, jobs = component_jobs(store.api, env, owner, readback=True)
    check(component_marker(prep) == (ticket, state["spent_sha256"]), "Missing original component marker")
    ident = state["component"]["controller"]
    base = f"actions/runs/{ident}/attempts/1"
    run = store.api("GET", base)
    check(run["id"] == ident and run["workflow_id"] == RECOVERY_ID and run["path"] == RECOVERY_WORKFLOW
          and run["event"] == "workflow_run" and run["head_branch"] == "main" and run["run_attempt"] == 1
          and run["head_sha"] == owner["source"] and run["repository"]["id"] == run["head_repository"]["id"] == REPO_ID,
          "Wrong component controller")
    page = store.api("GET", base + "/jobs?per_page=100")
    check(page["total_count"] == len(page["jobs"]) == 1, "Ambiguous component controller")
    job, = page["jobs"]
    check(job["name"] == "control" and job["run_id"] == ident and job["head_sha"] == owner["source"]
          and job["run_attempt"] == 1, "Unbound component controller")
    if run["status"] != "completed":
        return None
    if recovery and run["conclusion"] in ("failure", "cancelled"):
        # Only the separately fenced exact-ticket operation can use interrupted
        # original writer intent. Normal publication still needs positive attestation.
        check(job["status"] == "completed" and job["conclusion"] == run["conclusion"],
              "Ambiguous interrupted component controller")
        raw = recovery_job_log(job["id"])
        intents = [json.loads(m[2]) for line in raw.decode("utf-8").splitlines()
                   if (m := re.fullmatch(r"(\S+Z) CDEC prepared (.+)", line))
                   and utc(job["started_at"]) <= utc(m[1]) <= utc(job["completed_at"])]
        check(intents == [dict(parent=ticket, child=child, record_sha256=hashlib.sha256(encode(state)).hexdigest())],
              "Missing original component write intent")
        return state
    check(run["conclusion"] == job["conclusion"] == "success" and job["status"] == "completed"
          and sum(s["name"] == "Verified CDEC component " + child and s["status"] == "completed"
                  and s["conclusion"] == "success" for s in job["steps"]) == 1, "Missing component attestation")
    return state


def receive_authority(env, successor, now):
    """Both workflows must see the same opt-in bound to the complete SWE grant."""
    import snow_pillow_daily_gate as gate

    validate_owner(successor)
    rule = env.get("CDEC_RECEIVE_RULE") or ""
    raw = env.get("SWE_CLEARANCE", "")
    match = re.fullmatch(r"swe-recv-next-day-v1/([0-9a-f]{64})/(standing|[1-9][0-9]{0,10})", rule)
    check(match and match[1] == hashlib.sha256(raw.encode()).hexdigest()
          and (match[2] == "standing" or now < int(match[2]))
          and env.get("SHARED_PROVIDER_HOLD") == "false"
          and not env.get("SWE_RECOVERY") and not env.get("SWE410_APPLY")
          and successor["feed"] == "swe" and successor["attempt"] == 1
          and successor["source"] == env["GITHUB_SHA"], "No SWE receive authority")
    return gate.checkpoint_fields(gate.standing_bindings(raw)[0])


def admitted_build(api, env, successor, now):
    """Only the controller requires a live build after both ordinary admission steps."""
    import snow_pillow_daily_gate as gate

    current, prep, _ = component_jobs(api, env, successor)
    steps = prep["steps"]
    prefix = steps[:len(SWE_BEFORE_BUILD)]
    builds = [s for s in steps if s["name"] == BUILD["swe"]]
    check(current["status"] == prep["status"] == "in_progress"
          and [s["name"] for s in prefix] == list(SWE_BEFORE_BUILD)
          and all(s["status"] == "completed" and s["conclusion"] == "success" for s in prefix)
          and len(builds) == 1 and steps[len(prefix)] == builds[0]
          and [s for s in steps if s["status"] == "in_progress"] == builds,
          "No admitted successor")
    opened = gate.created_at(current)
    check(opened.timestamp() <= utc(builds[0]["started_at"]) <= now
          < gate.opportunity(opened).release.timestamp(), "Closed SWE opportunity")
    return prep, gate.opportunity(opened)


def review_receive_claim(store, env, successor, now, *, selection=None):
    """Read-only screen. The writer always re-reads the protected evidence."""
    from cdec_session import spend_totals
    import snow_pillow_daily_gate as gate

    first, source, _, _ = receive_authority(env, successor, now.timestamp())
    api = store.api
    if selection is None:
        rev, state = store.read()
        check(public_state(state)["state"] == "unresolved" and "component" in state
              and verify_component_child(store, rev, env) == state, "Unverified component")
        check(reviewed_terminal_source(api, successor["source"], source, gate.SOURCE, releases=()),
              "Changed SWE continuation source")
    else:
        # Already authenticated by swe_cdec_activity. No writer uses this shortcut.
        rev, state = selection
    owner = state["owner"]
    ticket, _ = store.read_commit(state["ticket"])
    check(len(ticket["parents"]) == 1, "No single episode parent")
    start = oid(ticket["parents"][0]["sha"])
    check(store.read_commit(start)[1] == CLEAR, "No fresh CDEC episode")
    authenticator(api, env)(store, start, CLEAR)
    rows = state["component"]["receipt"]["transfers"]
    counts, _, charged = spend_totals(rows)
    check(rows[-1] == ["CDEC", -1, 0, "transport_error", "unknown", False]
          and all(r[2:] == [200, "ok", "none", True] for r in rows[:-1]),
          "Additional failure or restriction")

    # transport_error alone also covers send, TLS and partial-file errors.
    # Require the exact native build diagnostic and its adjacent debit witness.
    prior, job, graph = component_jobs(api, env, owner, readback=True)
    check(prior["status"] == "completed" and prior["conclusion"] == "success"
          and len(graph) == 2 and all(j["status"] == "completed" and j["conclusion"] == "success"
                                      for j in graph), "Incomplete prior delivery")
    build, = [s for s in job["steps"] if s["name"] == BUILD["swe"]]
    log = recovery_job_log(job["id"]).decode("utf-8-sig").splitlines()
    indices = [i for i, line in enumerate(log) if "SWE CDEC unverified headers:" in line]
    check(len(indices) == 1 and indices[0] + 1 < len(log), "Ambiguous receive evidence")
    i = indices[0]
    stamp, _, diagnostic = log[i].partition(" ")
    debit_time, _, debit = log[i+1].partition(" ")
    check(diagnostic == "SWE CDEC unverified headers: result=curl_error_recv_error header_bytes=0 status=0"
          and debit == f"SWE_HTTP CDEC attempts={counts['CDEC']} status=0 body_bytes=NA cumulative_charge={charged}"
          and utc(build["started_at"]) <= utc(stamp) <= utc(debit_time) <= utc(build["completed_at"]),
          "Unbound receive evidence")

    publisher, = [j for j in graph if j["name"] == "publish-to-main"]
    published = ("Verify SWE term and predecessor before publication",
                 "Reconcile and publish Snow Pillow candidate onto current main",
                 "Read back the published generation")
    created = gate.created_at(prior)
    previous = gate.opportunity(created)
    steps = [s for s in publisher["steps"] if s["name"] in published
             or s["name"].startswith("Retain SWE generation ")]
    check(gate.outcomes(job, gate.CANDIDATE_STEPS) == [(n, "success") for n in gate.CANDIDATE_STEPS]
          and len(steps) == 4 and tuple(s["name"] for s in steps[:3]) == published
          and re.fullmatch(r"Retain SWE generation [0-9a-f]{40}-[0-9a-f]{64}-" + previous.key,
                           steps[-1]["name"])
          and all(s["status"] == "completed" and s["conclusion"] == "success" for s in steps),
          "Missing SWE publication readback")
    last = gate.debit(previous, created, job, {}, {})
    current, prep, _ = component_jobs(api, env, successor)
    opened = gate.created_at(current)
    window = gate.opportunity(opened)
    check(current["status"] == prep["status"] == "in_progress"
          and current["run_number"] > prior["run_number"] and successor["run"] != owner["run"]
          and window.day >= first and window.day > max(last, previous.day)
          and utc(prior["updated_at"]) <= opened.timestamp() <= now.timestamp()
          and now < window.release, "Not a later ordinary SWE day")
    gate.check_enabled(lambda path: api("GET", path))
    if selection is None:
        admitted_build(api, env, successor, now.timestamp())
    check(store.tip() == rev, "Parent changed during review")
    return rev, successor.copy()


def receive_claim(store, env, parent, owner, expected, rule):
    """Consume exactly this unresolved parent. Never publish an intermediate clear."""
    import snow_pillow_daily_gate as gate

    api = store.api
    rev, _ = review_receive_claim(store, env, owner, datetime.fromtimestamp(time.time(), timezone.utc))
    check(expected == rev, "Continuation demand on stale parent")

    def before_claim():
        # Variables are queue snapshots. As for ordinary SWE authority,
        # disable SWE and drain outstanding work before changing a grant.
        job = checked_attempt(api, parent)
        check(job and owner_for(parent, job) == owner and job["status"] == "in_progress",
              "Collector ended before ownership")
        live, window = admitted_build(api, env, owner, time.time())
        expires = demand(api, owner, expected, live, time.time(), rule)
        check(store.tip() == expected, "Continuation parent changed")
        check(api("GET", f"actions/workflows/{RECOVERY_ID}")["state"] == "active",
              "Controller revoked")
        gate.check_enabled(lambda path: api("GET", path))
        now = time.time()
        receive_authority(env, owner, now)
        check(env["CDEC_RECEIVE_RULE"] == rule and expires and now < min(expires, window.release.timestamp()),
              "Expired or changed continuation demand")

    return store.replace(expected, dict(CLEAR, state="owned", owner=owner), before_claim=before_claim)


def swe_cdec_activity(reader, env, now, collector=None):
    """A verified provider hold can exclude CDEC from this SWE attempt."""
    tip, state = reader.read()
    public_state(state)
    if state["state"] == "unresolved":
        api = reader.api
        verify_rules(api, int(env["CDEC_RULESET_ID"]), env["CDEC_RULESET_VERSION"])
        commit, entry = reader.read_commit(tip)
        ticket = state["ticket"]
        _, original = reader.read_commit(ticket)
        check(entry == state and [p["sha"] for p in commit["parents"]] == [ticket]
              and original == dict(CLEAR, state="owned", owner=state["owner"]),
              "Unbound CDEC accounting child")
        if "component" in state:
            check(verify_component_child(reader, tip, env) == state, "Incomplete component accounting")
            check(reader.tip() == tip, "CDEC restriction changed")
            if collector is not None and env.get("CDEC_RECEIVE_RULE"):
                try:
                    review_receive_claim(reader, env, collector.owner, datetime.fromtimestamp(now, timezone.utc),
                                         selection=(tip, state))
                except (Hold, KeyError, IndexError, TypeError, ValueError, OSError):
                    # Failure of optional evidence never clears the restriction.
                    # The underlying component accounting above remains mandatory.
                    return "skip"
                collector.receive_parent = tip
                collector.receive_rule = env["CDEC_RECEIVE_RULE"]
                return "allowed"
            return "skip"
        expected, _ = failure_evidence(api, env, state["owner"], ticket)
        check(expected == state and reader.tip() == tip, "Changed CDEC accounting evidence")
        return "skip"
    if state["state"] == "hold":
        check(state["observed"] <= now, "Future CDEC hold observation")
        authenticator(reader.api, env)(reader, tip, state)
        if state["until"] is None or state["until"] > now:
            check(reader.tip() == tip, "CDEC hold changed during admission")
            return "skip"
    from cdec_live import can_claim
    can_claim(state, now)
    return "allowed"


def build(env):
    kind, _, _ = event_context(env)
    def terminal(raw):
        receipt = json.loads(raw)
        ticket, record = receipt["ticket"], receipt["record"]
        label = terminal_label(raw)
        # Only this supervisor has the artifact capability. R has only direction-restricted FIFOs.
        upload_ready(end_prefix(owner) + label.replace(" ", "_"), env, days=35 if kind == "swe" else 1)
        end = time.monotonic() + 90
        while time.monotonic() < end:
            if terminal_committed(store.reader,ticket,owner,record):
                record_output(raw)
                return
            time.sleep(3)
        raise Hold("Unconfirmed terminal transition")
    owner, store = prepare_store(env, lambda name: upload_ready(name, env), terminal)
    child_env = {"PATH": "/usr/bin:/bin"}
    if kind != "proof":
        temp = Path(env["RUNNER_TEMP"]).resolve(strict=True)
        out = (temp / ("snow-pillow-build-root" if kind == "swe" else "cdec-reservoir-candidate/candidate")
               / "docs/data")
        out.mkdir(parents=True, exist_ok=True)
        check(out.resolve() == out, "Unexpected candidate root")
        # The isolated uid writes only its existing disposable candidate directory.
        names = ({"snow_pillow_latest.geojson","snow_pillow_latest_summary.json","snow_pillow_current_wy_trace.csv",
                  "snow_pillow_current_wy_trace_summary.json"} if kind == "swe" else set())
        for path in out.iterdir():
            check(path.name in names and stat.S_ISREG(path.lstat().st_mode) and path.stat().st_nlink == 1,
                  "Unexpected output preimage")
            path.chmod(0o660)
        out.chmod(0o2770)
        child_env["CDEC_OUT"] = str(out)
        if kind == "swe":
            child_env["SNOW_PILLOW_FETCH_END_DATE"] = env["SNOW_PILLOW_FETCH_END_DATE"]
            child_env["SWE_CDEC_ACTIVITY"] = swe_cdec_activity(store.reader, env, int(time.time()), store)
            store.cdec_excluded = child_env["SWE_CDEC_ACTIVITY"] == "skip"
    libs = subprocess.check_output(["Rscript","--vanilla","-e",
            'cat(normalizePath(find.package("jsonlite"),mustWork=TRUE))'], text=True, timeout=15).strip()
    workspace = Path(env["GITHUB_WORKSPACE"]).resolve(strict=True)
    source = workspace
    if kind == "proof":
        source = workspace / "tests/cdec_backoff/live-fixture"
        child_env["CDEC_FIXTURE_DRIVER"] = str(workspace / "tests/cdec_backoff/driver.R")
    child_env.update(CDEC_SRC=str(source), CDEC_RSCRIPT=shutil.which("Rscript"),
                     CDEC_RLIB=str(Path(libs).parent))
    launcher = Path(__file__).with_name("cdec_linux_child.py")
    # Preserve existing R accounting logs. The isolated child cannot reach the
    # workflow command files or the supervisor's random stop-commands capability.
    stop = secrets.token_hex(32)
    print("::stop-commands::" + stop, flush=True)
    try:
        with tempfile.NamedTemporaryFile(prefix="cdec-boundary-") as canary:
            canary.write(b"harmless qualification marker")
            canary.flush()
            child_env["CDEC_CANARY_PATH"] = canary.name
            rc = run_collector(store, owner, [sys.executable,"-B",str(launcher),kind], child_env,
                               pipe_group=os.getgid(), component_exit=(lambda session: close_component(
                                   env, store, session, out.parents[1])) if kind == "swe" else None, failed_exit=(lambda session, rc: retain_failed_swe(
                                   env, store, session, rc)) if kind == "swe" else None)
    finally:
        print("::" + stop + "::", flush=True)
    if kind == "proof":
        check(rc == 75 and store.closed and getattr(store, "final", None) == "hold",
              "Qualification did not report an authenticated refusal")
    else:
        check(rc == 0, "Builder failed; preserve the last good generation")


BUILD = {"swe": "Build isolated Snow Pillow candidate",
         "reservoir": "Build latest CDEC reservoir GeoJSON",
         "proof": "Exercise isolated CDEC phase"}
CODES = {"/dynamicapp/req/JSONDataServlet": "S", "/dynamicapp/getAll": "G",
         "/reportapp/javareports": "R"}
TERMINAL_PREFIX = "CDEC terminal "


def terminal_label(raw):
    receipt = json.loads(raw)
    ticket = oid(receipt["ticket"])
    entry = public_state(receipt["record"])
    if entry == CLEAR:
        return ticket + " clear"
    check(entry["state"] == "hold", "Unexpected terminal type")
    return " ".join((ticket, "hold", CODES[entry["route"]], str(entry["http_status"]),
                     str(entry["observed"]), str(entry["until"]), str(int(entry["redirected"]))))


def terminal_evidence(kind, owner, ticket, job):
    """Use a successful, ordered, authenticated metadata step from a reviewed build."""
    steps = job["steps"]
    build = [s for s in steps if s["name"] == BUILD[kind]]
    marks = [s for s in steps if s["name"].startswith(TERMINAL_PREFIX)]
    check(len(marks) <= 1 and len(build) <= 1, "Ambiguous terminal evidence")
    if not marks or marks[0]["status"] != "completed":
        return None
    mark, = marks
    check(len(build) == 1 and build[0]["status"] == "completed"
          and mark["number"] == build[0]["number"] + 1 and mark["conclusion"] == "success",
          "Invalid terminal attestation step")
    label = mark["name"][len(TERMINAL_PREFIX):]
    return decode_label(owner,ticket,label), build[0]["conclusion"]


def decode_label(owner,ticket,label):
    parts = label.split(" ")
    check(len(label) <= 112 and parts[0] == ticket and
          ((len(parts) == 2 and parts[1] == "clear") or
           (len(parts) == 7 and parts[1] == "hold")), "Invalid terminal label")
    entry = CLEAR
    if parts[1] == "hold":
        _, _, code, status, observed, until, redirect = parts
        routes = {v:k for k,v in CODES.items()}
        check(code in routes and redirect in ("0","1"), "Unknown outcome fields")
        entry = public_state({"scope": CLEAR["scope"], "state":"hold", "owner":owner,
                              "route":routes[code], "http_status":int(status),
                              "observed":int(observed), "until":None if until == "None" else int(until),
                              "redirected":redirect == "1"})
    raw = encode({"ticket":ticket, "record":entry}).decode().strip()
    check(terminal_label(raw) == label, "Noncanonical outcome")
    return raw



def end_prefix(owner):
    return f"cdec-end-{owner['run']}-{owner['attempt']}-{owner['job']}-"


def phase_receipt(api,kind,owner,ticket,job):
    """Authenticate a signal created inside the exact reviewed build step.

    Clear may authorize release before unrelated provider work finishes. An
    ordinary job exit or an arbitrary upload can never substitute for this proof.
    """
    builds = [s for s in job["steps"] if s["name"] == BUILD[kind]]
    check(len(builds) <= 1, "Ambiguous build step")
    if not builds or builds[0]["status"] not in ("in_progress","completed"):
        return None
    page = api("GET", f"actions/runs/{owner['run']}/artifacts?per_page=100")
    rows = page["artifacts"]
    check(page["total_count"] == len(rows) == len({a["id"] for a in rows}),
          "Incomplete terminal inventory")
    prefix = end_prefix(owner)
    signals = [a for a in rows if a["name"].startswith(prefix)]
    check(len(signals) <= 1, "Conflicting terminal signals")
    if not signals:
        return None
    row, = signals
    name = row["name"]
    verify_artifact(row,name,owner)
    stamp = utc(row["created_at"])
    step = builds[0]
    check(utc(step["started_at"]) <= stamp <= time.time()
          and (step["status"] == "in_progress" or stamp <= utc(step["completed_at"])),
          "Terminal signal outside the authenticated provider-facing step")
    return decode_label(owner,ticket,name[len(prefix):].replace("_"," ")), "phase_complete"


def producer_context(env, event):
    """Derive parent identity only from the trusted default-branch workflow_run event."""
    check(env["GITHUB_EVENT_NAME"] == "workflow_run" and env["GITHUB_JOB"] == "control"
          and env["GITHUB_WORKFLOW_REF"] == REPO + "/.github/workflows/cdec-live-control.yml@refs/heads/main"
          and env["GITHUB_SHA"] == env["GITHUB_WORKFLOW_SHA"]
          and env["GITHUB_RUN_ATTEMPT"] == "1" and env["GITHUB_REF"] == "refs/heads/main"
          and event["action"] == "requested" and event["repository"]["id"] == REPO_ID,
          "Unexpected controller event")
    run = event["workflow_run"]
    kinds = [k for k,v in PATHS.items() if v == run["path"]]
    check(len(kinds) == 1 and run["head_repository"]["id"] == REPO_ID and run["head_branch"] == "main"
          and run["head_sha"] == env["GITHUB_SHA"] and run["run_attempt"] == 1,
          "Unbound producer workflow or source")
    kind = kinds[0]
    if kind == "proof":
        check(env["CDEC_MODE"] == "proof" and str(run["workflow_id"]) == env["CDEC_QA_WORKFLOW_ID"],
              "Unapproved proof workflow")
    else:
        check(env["CDEC_MODE"] == "production" and run["workflow_id"] == WORKFLOW_IDS[kind],
              "Unsupported production workflow")
    parent = dict(env, CDEC_WORKFLOW=kind, GITHUB_EVENT_NAME=run["event"], GITHUB_RUN_ID=str(run["id"]),
                  GITHUB_WORKFLOW_REF=REPO + "/" + PATHS[kind] + "@refs/heads/main")
    event_context(parent)
    return parent


SOURCE_PATHS = (".github/workflows/cdec-live-control.yml", ".github/actions/cdec-controlled-build",
                "scripts/cdec_live_jobs.py", "scripts/cdec_live.py", "scripts/cdec_control_entry.py",
                "scripts/cdec_linux_child.py", "scripts/cdec_record.py", "scripts/cdec_supervise.py",
                "scripts/cdec_session.py", "scripts/cdec_backoff.py", "scripts/cdec_control.R")


def source_identity(api, source, paths):
    commit = api("GET", "git/commits/" + oid(source))
    check(commit["sha"] == source, "Unknown historical execution source")
    root = oid(commit["tree"]["sha"])
    cache = {}
    result = {}
    for path in paths:
        current = root
        parts = path.split("/")
        for index, part in enumerate(parts):
            if current not in cache:
                tree = api("GET", "git/trees/" + current)
                check(tree["sha"] == current and tree["truncated"] is False, "Incomplete source tree")
                cache[current] = {i["path"]:i for i in tree["tree"]}
                check(len(cache[current]) == len(tree["tree"]), "Ambiguous source path")
            # A complete, nontruncated scripts tree proves absence on the
            # original releases. A failed tree read never proves absence.
            if path == PAGES_HELPER and index == len(parts)-1 and part not in cache[current]:
                current = None
                break
            item = cache[current][part]
            final = index == len(parts)-1
            folder = not final or path in (".github/actions/cdec-controlled-build", ".github/actions/setup-r-hardened")
            check((item["type"],item["mode"]) == (("tree","040000") if folder else ("blob","100644")),
                  "Unexpected executable mode")
            current = oid(item["sha"])
        result[path] = current
    return result


# Previously deployed standing release. This comparison authenticates terminal
# evidence only. It grants no authority to start work under historical source.
PR102_SOURCE = "d806267076c935a1e6510b3c764191ba5a8c374f"


# Full source closures authorized to attest historical terminal records. These
# releases cannot authorize a new claim. Retire a witness once no supported
# protected predecessor or custody replay needs its closure.
PR104_SOURCE = "30fd13f60a5b29bc50997320c60ec0eed0a007df"
PR107_SOURCE = "5ec9917f29e89133fcdadb7d467e2d866020f9b8"
PR110_SOURCE = "01222ee49ba53821bc964a7aeaf01c4dce001ed7"
PR111_SOURCE = "039a283b6b8298f50dbd38a4f74c97d6ea09b9ee"
PR114_SOURCE = "fc3df14765b748d4cc86787fd932975845bb7cd7"
PR121_SOURCE = "ed5fd758a5cdb187dcd33abe48057be1421b5b8f"
PR122_SOURCE = "f5c2772bc26682c72106b140ffa05dd514e51407"
PR123_SOURCE = "90cad69e65b91275e28248ee5c3cbf18382b15d5"
PR124_SOURCE = "be64e75a7ef56415a82bf0da2c3299008847024f"
PR128_SOURCE = "1eb3f53f7033131cfe146f1b60a6a77f3a3e1f9c"
PR130_SOURCE = "0a81da67894475807b9f675ddcfc642cf1189355"
PR131_SOURCE = "385c4b37a66fa5a307ea1f1dc8aac0a75efbffe8"
PR134_SOURCE = "d1a0dfddf52e71ab3df51db00b8a05866a501dec"
PAGES_HELPER = "scripts/pages_release_record.py"
PAGES_TERMINAL_RELEASES = (PR134_SOURCE, PR131_SOURCE, PR130_SOURCE, PR128_SOURCE, PR124_SOURCE)
TERMINAL_RELEASES = (*PAGES_TERMINAL_RELEASES, PR123_SOURCE, PR122_SOURCE, PR121_SOURCE, "9f5ef518d4c292f4167de08332e781fd122b57c0", PR114_SOURCE, "ee8782c136bf46b051120c709846ab1394c66421", PR111_SOURCE, PR110_SOURCE, PR107_SOURCE, PR104_SOURCE, PR102_SOURCE)


def reviewed_terminal_source(api, historical, current, paths, *, releases=TERMINAL_RELEASES):
    if oid(historical) == oid(current):
        return True

    # For a cross-release receipt, authenticate the entire old SWE closure
    # as well as any additional producer-specific paths (e.g. Reservoirs).
    from snow_pillow_daily_gate import SOURCE
    complete = tuple(dict.fromkeys((*SOURCE, *paths)))
    observed = source_identity(api, historical, complete)
    if observed[PAGES_HELPER] is not None:
        if observed == source_identity(api, current, complete):
            return True
        # Only terminal readers opt in to earlier Pages-enabled closures.
        return any(release in releases and observed == source_identity(api, release, complete)
                   for release in PAGES_TERMINAL_RELEASES)
    # Only pinned pre-Pages witnesses can match an absent helper. Compare
    # every original path, including any additional Reservoirs dependencies.
    return any(observed == source_identity(api, release, complete) for release in releases)


# Reviewed custody of a phase signal verified before its hosted expiry. The
# trusted controller logged this exact direct child before the build was cancelled.
# Retire this witness when this child is outside supported predecessor history.
RESERVOIR_PHASE_CUSTODY = {
    "6154a0fce7f2e605fb073f54b1ab660246c8f493": (
        "e714f4a2fd4c36992fd5de33c04ddc2a8a244382",
        "2026-12-12T11:04:27Z",
        16514995412,
        "d1f8112ebe5bcc736743e1587a45cecdc21b6c5c60edab5ed9504465310cdae2",
        "3caf7134d3d61e37dc91b9512539714b02a67711465b66b6f66428ce413a6d9d",
        48768446091,
        "310f9a53bf4f0434506b4581ec612e098b54a3adff01e58a16eedfdddd2128c6",
    ),
}


def verify_custodied_phase(api, owner, ticket, rows, receipt):
    child, _, artifact_id, artifact_digest, producer_graph, controller_id, controller_graph = receipt
    store = GitRecord(api)
    commit, state = store.read_commit(child)
    _, claimed = store.read_commit(ticket)
    check(store.tip() == child and state == CLEAR and [p["sha"] for p in commit["parents"]] == [ticket]
          and claimed == dict(CLEAR, state="owned", owner=owner) and incident_graph(rows) == producer_graph,
          "Custodied phase owner, child or producer graph changed")
    path = f"actions/runs/{controller_id}/attempts/1"
    run = api("GET", path)
    check(run["id"] == controller_id and run["run_attempt"] == 1 and run["head_sha"] == owner["source"]
          and run["head_branch"] == "main" and run["path"] == RECOVERY_WORKFLOW
          and run["workflow_id"] == RECOVERY_ID and run["event"] == "workflow_run"
          and run["repository"]["id"] == run["head_repository"]["id"] == REPO_ID
          and (run["status"], run["conclusion"]) == ("completed", "success"),
          "Untrusted custodied phase controller")
    jobs = api("GET", path + "/jobs?per_page=100")
    check(len(jobs["jobs"]) == jobs["total_count"] == 1 and incident_graph(jobs["jobs"]) == controller_graph,
          "Changed custodied phase controller graph")
    job, = jobs["jobs"]
    check(job["run_id"] == controller_id and job["run_attempt"] == 1 and job["head_sha"] == owner["source"]
          and job["status"] == "completed", "Unbound custodied phase controller job")
    # A deleted expired signal is covered by the reviewed custody record. A
    # remaining signal must match the original immutable metadata exactly.
    page = api("GET", f"actions/runs/{owner['run']}/artifacts?per_page=100")
    items = page["artifacts"]
    check(page["total_count"] == len(items) == len({r["id"] for r in items}), "Incomplete terminal inventory")
    signals = [r for r in items if r["id"] == artifact_id or r["name"].startswith(end_prefix(owner))]
    check(len(signals) <= 1, "Conflicting terminal signals")
    for row in signals:
        metadata = [row[k] for k in ("id", "name", "digest", "size_in_bytes", "created_at", "expires_at")]
        metadata += [row["workflow_run"][k] for k in ("id", "head_branch", "head_sha", "repository_id", "head_repository_id")]
        check(hashlib.sha256(encode(metadata)).hexdigest() == artifact_digest, "Changed custodied phase signal")


def recorded_outcome(api, env, owner, ticket):
    base = f"actions/runs/{owner['run']}/attempts/1"
    run = api("GET",base)
    kinds = [k for k,v in PATHS.items() if v == run["path"]]
    check(len(kinds) == 1 and run["repository"]["id"] == REPO_ID and run["head_repository"]["id"] == REPO_ID
          and run["run_attempt"] == owner["attempt"] == 1 and run["id"] == owner["run"]
          and run["head_sha"] == owner["source"] and run["head_branch"] == "main"
          and run["event"] in ("schedule","workflow_dispatch")
          and run["status"] in ("completed","in_progress"), "Untrusted prior acquisition")
    kind = kinds[0]
    paths = SOURCE_PATHS + (PATHS[kind],)
    if kind == "proof":
        check(run["workflow_id"] == int(env["CDEC_QA_WORKFLOW_ID"])
              and run["id"] == int(env["CDEC_ACCEPTED_PROOF_RUN"])
              and owner["source"] == oid(env["CDEC_ACCEPTED_PROOF_SOURCE"])
              and run["status"] == "completed" and run["conclusion"] == "success"
              and run["event"] == "workflow_dispatch" and owner["feed"] == "swe",
              "Unrecognized synthetic predecessor")
    else:
        check(kind == owner["feed"] and run["workflow_id"] == WORKFLOW_IDS[kind],
              "Historical feed mismatch")
        paths += (("scripts/build_snow_pillow_latest.R","scripts/snow_pillow_daily_http.R")
                  if kind == "swe" else ("scripts/build_cdec_reservoir_latest.R",))
    if kind != "proof":
        check(reviewed_terminal_source(api, owner["source"], env["GITHUB_SHA"], paths),
              "Historical CDEC execution closure changed")
    page = api("GET", base + "/jobs?per_page=100")
    rows = page["jobs"]
    check(len(rows) == len({j["id"] for j in rows}) == page["total_count"]
          and all(j["run_id"] == owner["run"] and j["run_attempt"] == 1
                  and j["head_sha"] == owner["source"] for j in rows), "Incomplete predecessor job history")
    check(len({j["name"] for j in rows}) == len(rows)
          and all(j["name"] in ("prepare-candidate","publish-to-main") for j in rows),
          "Unexpected predecessor job graph")
    jobs = [j for j in rows if j["name"] == "prepare-candidate"]
    check(len(jobs) == 1 and jobs[0]["id"] == owner["job"], "Unknown predecessor job")
    evidence = terminal_evidence(kind,owner,ticket,jobs[0])
    cancelled_reservoir = kind == "reservoir" and any(
        step["name"] == BUILD[kind] and step["conclusion"] == "cancelled"
        for step in jobs[0]["steps"]
    )
    if cancelled_reservoir:
        check(evidence is not None and evidence[1] == "cancelled"
              and json.loads(evidence[0])["record"] == CLEAR,
              "Missing cancelled Reservoirs clear attestation")
        check(run["status"] == jobs[0]["status"] == "completed"
              and run["conclusion"] == jobs[0]["conclusion"] == "cancelled"
              and any(j["name"] == "publish-to-main" and j["status"] == "completed"
                      and j["conclusion"] == "skipped" for j in rows),
              "Cancelled Reservoirs job graph incomplete")
        custody = RESERVOIR_PHASE_CUSTODY.get(ticket)
        if custody and time.time() >= utc(custody[1]):
            verify_custodied_phase(api, owner, ticket, rows, custody)
            return evidence[0], "phase_complete"
        phase = phase_receipt(api, kind, owner, ticket, jobs[0])
        check(phase == (evidence[0], "phase_complete"),
              "Unconfirmed cancelled Reservoirs phase completion")
        return phase
    if not evidence:
        # A terminal artifact can be minted only while the reviewed builder was the
        # sole executing job. Once publication starts prefer the bound metadata step.
        check(all(j["name"] == "prepare-candidate" or j["status"] in ("queued","pending","waiting")
                  or (j["status"] == "completed" and j["conclusion"] == "skipped") for j in rows),
              "Cannot attribute an artifact to a single job")
        evidence = phase_receipt(api,kind,owner,ticket,jobs[0])
    if kind == "swe" and evidence and evidence[1] == "failure" and json.loads(evidence[0])["record"] == CLEAR:
        phase = phase_receipt(api,kind,owner,ticket,jobs[0])
        check(phase == (evidence[0],"phase_complete"), "Unconfirmed failed-build phase completion")
        evidence = phase
    if kind == "proof":
        check(evidence is not None, "Missing approved proof terminal")
        rec = json.loads(evidence[0])["record"]
        check(rec["state"] == "hold" and rec["http_status"] == 429 and rec["until"] == rec["observed"]+60,
              "Unexpected qualification predecessor")
        parent = api("GET","git/commits/" + oid(ticket))
        check(parent["sha"] == ticket and [p["sha"] for p in parent["parents"]] == [oid(env["CDEC_ROOT"])],
              "Wrong qualification seed")
    return evidence


SWE410_TICKET = "8d7756dc4c90d76e7f65a29e351dac263230953b"
SWE410_OWNER = dict(feed="swe", run=47474611402, attempt=1, job=145530986982,
                    source="e2fd6a165b830049c6c5d8edb641972726c47d02")
SWE410_GRAPH = "151a6f8564de34cadc28765f1e3903e980528298a05f5c5960a1fba587682d95"


def incident_graph(jobs):
    data = [(j["id"], j["name"], j["conclusion"],
             [(s["number"],s["name"],s["conclusion"]) for s in j["steps"]])
            for j in sorted(jobs,key=lambda j:j["name"])]
    return hashlib.sha256(json.dumps(data,separators=(",",":")).encode()).hexdigest()


def incident_ticket(store):
    commit, prior = store.read_commit(SWE410_TICKET)
    check([p["sha"] for p in commit["parents"]] == ["2d9c99263f736da83a27041b625b329e2451228b"]
          and prior == dict(state="owned",scope=CLEAR["scope"],owner=SWE410_OWNER),
          "Wrong SWE410 owner or parent")


def incident_release(store, child):
    commit, state = store.read_commit(oid(child))
    check(state == CLEAR and [p["sha"] for p in commit["parents"]] == [SWE410_TICKET],
          "Wrong SWE410 disposition child")
    incident_ticket(store)


# A historical recorder is usable only after comparing its full execution closure.
PREVIOUS_SPEND_SOURCE = "90711a0e178de26002e37d30661a79445ccee3f9"
RECOVERY_WORKFLOW = ".github/workflows/cdec-live-control.yml"
RECOVERY_ID = 437830969


def failure_evidence(api, env, owner, ticket, download=None, *, completion_read=False):
    """Authenticate the original supervisor ledger before terminating a failed owner."""
    from cdec_session import spend_totals
    validate_owner(owner)
    check(owner["feed"] == "swe" and owner["attempt"] == 1, "Wrong failure owner")
    from snow_pillow_daily_gate import SOURCE
    base = f"actions/runs/{owner['run']}/attempts/1"
    run = api("GET", base)
    check(run["workflow_id"] == WORKFLOW_IDS["swe"] and run["path"] == PATHS["swe"]
          and run["repository"]["id"] == run["head_repository"]["id"] == REPO_ID
          and run["id"] == owner["run"] and run["head_sha"] == owner["source"]
          and run["head_branch"] == "main" and run["event"] in ("schedule", "workflow_dispatch")
          and run["run_attempt"] == 1
          and run["status"] == "completed" and run["conclusion"] == "failure", "Incomplete failed SWE attempt")
    if owner["source"] != env["GITHUB_SHA"]:
        previous = (PR128_SOURCE, PR123_SOURCE) + ((PREVIOUS_SPEND_SOURCE,) if run["event"] == "schedule" else ())
        check(reviewed_terminal_source(api, owner["source"], env["GITHUB_SHA"], SOURCE, releases=previous),
              "Unreviewed failure supervisor")
    page = api("GET", base + "/jobs?per_page=100")
    jobs = {j["name"]: j for j in page["jobs"]}
    check(len(jobs) == len(page["jobs"]) == page["total_count"] == 2
          and set(jobs) == {"prepare-candidate", "publish-to-main"}
          and all(j["run_id"] == owner["run"] and j["run_attempt"] == 1 and j["status"] == "completed"
                  and j["head_sha"] == owner["source"] and j["head_branch"] == "main" for j in jobs.values()),
          "Incomplete failed SWE jobs")
    prep, pub = jobs["prepare-candidate"], jobs["publish-to-main"]
    check(prep["id"] == owner["job"] and prep["conclusion"] == "failure"
          and pub["conclusion"] == "skipped" and pub["steps"] == [], "Unclosed failed SWE attempt")
    steps = prep["steps"]
    numbers = [s["number"] for s in steps]
    build, = [s for s in steps if s["name"] == BUILD["swe"]]
    before = SWE_BEFORE_BUILD
    after = ("CDEC terminal ", "Validate and describe Snow Pillow candidate artifact",
             "Upload validated Snow Pillow publication candidate")
    cleanup = ("Post Bind the isolated CDEC supervisor", "Post Install R package dependencies",
               "Post Check out exact source event", "Complete job")
    expected = ([(n, "success") for n in before] + [(BUILD["swe"], "failure")] +
                [(n, "skipped") for n in after] + [(n, "success") for n in cleanup])
    check(numbers == sorted(set(numbers)) and all(s["status"] == "completed" for s in steps)
          and [(s["name"], s["conclusion"]) for s in steps] == expected, "Unexpected failed SWE graph")
    page = api("GET", f"actions/runs/{owner['run']}/artifacts?per_page=100")
    rows = page["artifacts"]
    check(len({a["id"] for a in rows}) == len(rows) == page["total_count"], "Incomplete failure inventory")
    spent, = [a for a in rows if a["name"] == spend_name(owner)]
    check(all(a == spent or a["name"].startswith(f"cdec-ready-{owner['run']}-1-{owner['job']}-") for a in rows)
          and len(rows) <= 2, "Conflicting failure inventory")
    binding = spent["workflow_run"]
    check(binding["id"] == owner["run"] and binding["repository_id"] == binding["head_repository_id"] == REPO_ID
          and binding["head_sha"] == owner["source"] and binding["head_branch"] == "main"
          and spent["expired"] is False and 0 < spent["size_in_bytes"] <= 65536 and type(spent["id"]) is int
          and utc(build["started_at"]) <= utc(spent["created_at"]) <= utc(build["completed_at"]),
          "Unbound spent artifact")
    if completion_read:
        raw = recovery_step("receipt-download", recovery_bytes,
                            f"actions/artifacts/{spent['id']}/zip", spent["size_in_bytes"])
    elif download is None:
        raw = subprocess.check_output(["gh", "api", f"repos/{REPO}/actions/artifacts/{spent['id']}/zip"], timeout=20)
    else:
        raw = download(spent["id"])
    digest = hashlib.sha256(raw).hexdigest()
    check(len(raw) == spent["size_in_bytes"] and spent["digest"] == "sha256:" + digest, "Wrong spent bytes")
    rec = recovery_step("receipt-decode", json.loads, raw)
    check(encode(rec) == raw and set(rec) == {"version","owner","exit","transfers","control_refused",
          "accounting_error","ticket","disposition"} and type(rec["version"]) is int and rec["version"] == 1
          and rec["owner"] == owner and type(rec["exit"]) is int and 0 < rec["exit"] < 128
          and rec["ticket"] == oid(ticket) and rec["control_refused"] is False and rec["accounting_error"] is False
          and rec["disposition"] is None, "Unverified failed ownership")
    counts, _, _ = spend_totals(rec["transfers"])
    check(counts["CDEC"] > 0 and all(row[3] != "no_measurement" for row in rec["transfers"]),
          "Unreconciled acquisition spending")
    for _, size, status, kind, hold, headers in rec["transfers"]:
        if hold == "unknown":
            check(not headers and status == 0 and size == -1 and kind != "ok", "Contradictory unknown response")
        if hold == "none" and not headers:
            check(status == 0 and size == -1 and kind in ("curl_error_couldnt_connect",
                  "curl_error_couldnt_resolve_host"), "Unproved no-connection outcome")
    state = dict(scope=CLEAR["scope"], state="unresolved", owner=owner, ticket=ticket, spent_sha256=digest)
    return state, (spent["id"], incident_graph(list(jobs.values())), rec["transfers"])


def verify_reviewed_child(store, rev, commit, state, parent, restriction):
    """An ordinary forward Git write cannot mint the trusted controller's step attestation."""
    check(state == CLEAR and [p["sha"] for p in commit["parents"]] == [parent], "Wrong disposition child")
    match = re.fullmatch(r"Recover CDEC ([1-9][0-9]*) ([0-9a-f]{32})", commit["message"])
    check(match is not None, "Missing controller identity")
    api = store.api
    # A locator is only a hint. The named run must itself carry a successful
    # trusted controller attestation for these exact protected bytes.
    locators = json.loads(os.environ.get("CDEC_COMPLETIONS") or "{}")
    check(isinstance(locators, dict), "Invalid completion locator")
    controller = locators.get(rev, int(match[1]))
    check(type(controller) is int and controller > 0, "Invalid completion locator")
    base = f"actions/runs/{controller}/attempts/1"
    run = api("GET", base)
    check(run["id"] == controller and run["workflow_id"] == RECOVERY_ID and run["path"] == RECOVERY_WORKFLOW
          and run["event"] == "workflow_dispatch" and run["head_branch"] == "main" and run["run_attempt"] == 1
          and run["repository"]["id"] == run["head_repository"]["id"] == REPO_ID
          and run["status"] == "completed" and run["conclusion"] == "success", "Unverified manual controller")
    paths = SOURCE_PATHS + ("scripts/snow_pillow_daily_gate.py",)
    check(reviewed_terminal_source(api, run["head_sha"], os.environ["GITHUB_SHA"], paths),
          "Unknown recovery execution source")
    page = api("GET", base + "/jobs?per_page=100")
    check(page["total_count"] == len(page["jobs"]) == 1, "Ambiguous controller job")
    job, = page["jobs"]
    check(job["name"] == "control" and job["run_attempt"] == 1 and job["run_id"] == run["id"]
          and job["head_sha"] == run["head_sha"] and job["status"] == "completed" and job["conclusion"] == "success"
          and sum(s["name"] == "Verified CDEC recovery " + rev and s["status"] == "completed"
                  and s["conclusion"] == "success" for s in job["steps"]) == 1, "Unattested disposition child")
    blocked, _ = store.read_commit(parent)
    check([p["sha"] for p in blocked["parents"]] == [oid(restriction["ticket"])], "Disconnected failure ticket")
    _, owned = store.read_commit(restriction["ticket"])
    check(owned == dict(state="owned", scope=CLEAR["scope"], owner=restriction["owner"]), "Wrong failure ticket")


def recovery_step(stage, operation, *args, **kwargs):
    """Annotate a refusal at its innermost reviewed operation without changing its type."""
    try:
        return operation(*args, **kwargs)
    except Exception as exc:
        if not hasattr(exc, "_cdec_recovery_stage"):
            exc._cdec_recovery_stage = stage
        raise


def _download_target(location):
    from urllib.parse import urlsplit

    check(isinstance(location, str) and 0 < len(location) <= 16384
          and all(32 < ord(ch) < 127 for ch in location)
          and "\\" not in location and "#" not in location, "Invalid download redirect")
    url = urlsplit(location)
    host = url.hostname or ""
    # Accept only a destination supplied by the authenticated fixed GitHub API,
    # on an Actions service or a standard Azure Blob Storage HTTPS endpoint.
    trusted = (re.fullmatch(r"[a-z0-9]{3,24}\.blob\.core\.windows\.net", host)
               or re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+actions\.githubusercontent\.com", host))
    check(url.scheme == "https" and trusted and url.netloc.lower() in (host, host + ":443")
          and url.path.startswith("/") and not url.path.startswith("//"), "Invalid download redirect")
    return host, url.path + ("?" + url.query if url.query else "")


def recovery_bytes(path, maximum):
    """One authenticated HTTPS read plus at most one credential-free storage read."""
    from http.client import HTTPSConnection
    import signal
    import ssl

    job_log = re.fullmatch(r"actions/jobs/([1-9][0-9]*)/logs", path)
    artifact = re.fullmatch(r"actions/artifacts/([1-9][0-9]*)/zip", path)
    check((job_log or artifact) and type(maximum) is int
          and 0 < maximum <= (1024 * 1024 - 1 if job_log else 65536), "Invalid download binding")
    item = ("log-" + job_log[1]) if job_log else ("artifact-" + artifact[1])
    host, target = "api.github.com", f"/repos/{REPO}/{path}"
    token = os.environ.get("GH_TOKEN")
    check(bool(token), "Missing job read identity")
    headers = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
               "User-Agent": "brim-cdec-control"}
    def expired(signum, frame):
        raise TimeoutError("Download deadline")
    prior = signal.signal(signal.SIGALRM, expired)
    hop = "api"
    try:
        signal.setitimer(signal.ITIMER_REAL, 20)
        for hop in ("api", "download"):
            conn = HTTPSConnection(host, timeout=20)
            try:
                conn.request("GET", target, headers=headers)
                with conn.getresponse() as response:
                    print(f"item={item} hop={hop} http={response.status}", flush=True)
                    if hop == "api" and response.status in (301, 302, 303, 307, 308):
                        locations = response.headers.get_all("Location") or []
                        check(len(locations) == 1, "Invalid download redirect")
                        host, target = _download_target(locations[0])
                        headers = {"User-Agent": "brim-cdec-control"}
                        continue
                    check(response.status == 200, "Unsupported download response")
                    sizes = response.headers.get_all("Content-Length") or []
                    check(not sizes or (len(sizes) == 1 and re.fullmatch(r"[0-9]{1,12}", sizes[0])
                          and 0 < int(sizes[0]) <= maximum), "Invalid recovery download size")
                    data = response.read(maximum + 1)
                    check(0 < len(data) <= maximum and (not sizes or len(data) == int(sizes[0])),
                          "Invalid recovery download size")
                    return data
            finally:
                conn.close()
    except Exception as exc:
        category = ("timeout" if isinstance(exc, TimeoutError) else
                    "tls" if isinstance(exc, ssl.SSLError) else
                    "refused" if isinstance(exc, Hold) else "transport")
        print(f"item={item} hop={hop} category={category}", flush=True)
        raise
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, prior)


def recovery_job_log(job_id):
    return recovery_bytes(f"actions/jobs/{job_id}/logs", 1024 * 1024 - 1)


def confirm_completion_tip(store, target):
    check(store.read() == (target, CLEAR), "Completion tip changed")


def interrupted_decision(store, fields, dispatch):
    """Bind the original failed first attempt, approved decision and prepared intent."""
    child, original, job_id, log_hash = fields[13:]
    check(all(re.fullmatch(r"[1-9][0-9]*", n) for n in (original, job_id)) and
          re.fullmatch(r"[0-9a-f]{64}", log_hash), "Invalid original controller identity")
    commit, state = recovery_step("resolution-child", store.read_commit, child)
    check(state == CLEAR and [p["sha"] for p in commit["parents"]] == [oid(fields[5])]
          and re.fullmatch("Recover CDEC " + original + r" [0-9a-f]{32}", commit["message"]),
          "Wrong interrupted child")
    api = store.api
    path = "actions/runs/" + original + "/attempts/1"
    prior = recovery_step("original-run", api, "GET", path)
    check(prior["id"] == int(original) and prior["repository"]["id"] == prior["head_repository"]["id"] == REPO_ID
          and prior["workflow_id"] == RECOVERY_ID and prior["path"] == RECOVERY_WORKFLOW
          and prior["head_branch"] == "main" and prior["event"] == "workflow_dispatch"
          and prior["run_attempt"] == 1 and prior["status"] == "completed" and prior["conclusion"] == "failure"
          and prior["run_number"] < dispatch["run_number"]
          and str(prior["actor"]["id"]) == str(prior["triggering_actor"]["id"]) == fields[2],
          "Unverified interrupted controller")
    check(recovery_step("historical-source", reviewed_terminal_source, api, prior["head_sha"], fields[1], SOURCE_PATHS),
          "Unknown interrupted controller source")
    jobs = recovery_step("original-job", api, "GET", path + "/jobs?per_page=100")
    check(len(jobs["jobs"]) == jobs["total_count"] == 1, "Ambiguous interrupted job")
    job, = jobs["jobs"]
    check(job["id"] == int(job_id) and job["run_id"] == prior["id"] and job["name"] == "control"
          and job["head_sha"] == prior["head_sha"] and job["run_attempt"] == 1
          and job["status"] == "completed" and job["conclusion"] == "failure",
          "Wrong interrupted job")
    raw = recovery_step("original-log-download", recovery_job_log, job["id"])
    check(hashlib.sha256(raw).hexdigest() == log_hash, "Changed original recovery log")
    lines = raw.decode("utf-8").splitlines()
    decisions = [m[1].split("/") for line in lines if
                 (m := re.fullmatch(r"\S+Z   SWE_RECOVERY: (\S+)", line))]
    intents = [(utc(m[1]), json.loads(m[2])) for line in lines if
               (m := re.fullmatch(r"(\S+Z) CDEC prepared (.+)", line))]
    intent = {"parent": fields[5], "child": child, "record_sha256": hashlib.sha256(encode(CLEAR)).hexdigest()}
    times = [stamp for stamp, item in intents if item == intent]
    check(len(decisions) == len(times) == 1 and len(decisions[0]) == 13, "Missing original recovery intent")
    before, = decisions
    check(before[:4] == ["resolve-cdec", prior["head_sha"], fields[2], str(prior["run_number"])]
          and before[5] in (fields[5], fields[6]) and before[6:] == fields[6:13]
          and re.fullmatch("[0-9]{1,10}", before[4])
          and utc(prior["created_at"]) <= utc(job["started_at"]) <= times[0] <= utc(job["completed_at"])
          and times[0] < int(before[4]) <= utc(prior["created_at"]) + 3600,
          "Original resolution decision mismatch")
    return prior["head_sha"]


def recovery_ledger(store, env, owner, ticket, expected, completion=False):
    if expected != ticket:
        _, state = store.read_commit(expected)
        if "component" in state:
            check(verify_component_child(store, expected, env, recovery=True) == state and state["owner"] == owner
                  and state["ticket"] == ticket, "Wrong recovery component")
            run, _, jobs = component_jobs(store.api, env, owner, readback=True)
            check(run["status"] == "completed" and len(jobs) == 2
                  and all(j["status"] == "completed" for j in jobs), "Component run still active")
            witness = state["component"]
            return state, (witness["artifact"], incident_graph(jobs), witness["receipt"]["transfers"])
    return failure_evidence(store.api, env, owner, ticket, completion_read=completion)


def recover_failed(env, event):
    raw = env["SWE_RECOVERY"]
    check(not env.get("SWE410_APPLY") and event["inputs"] == {"swe410_decision": raw}
          and env["GITHUB_JOB"] == "control" and env["GITHUB_ACTIONS"] == "true"
          and env["GITHUB_EVENT_NAME"] == "workflow_dispatch" and env["CDEC_MODE"] == "production"
          and env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_REPOSITORY_ID"] == str(REPO_ID)
          and env["GITHUB_RUN_ATTEMPT"] == "1" and env["GITHUB_REF"] == "refs/heads/main"
          and env["GITHUB_WORKFLOW_REF"] == REPO + "/" + RECOVERY_WORKFLOW + "@refs/heads/main"
          and event["repository"]["id"] == REPO_ID and env["SWE410_CLEARANCE_ABSENT"] == "true"
          and env["SHARED_PROVIDER_HOLD"] == "false", "Unbound recovery dispatch")
    fields = raw.split("/")
    completion = fields[0] == "complete-cdec"
    check(len(fields) == (17 if completion else 13), "Invalid recovery decision fields")
    action, source, actor, slot, expiry, expected, ticket, run, job, origin, artifact, digest, graph = fields[:13]
    check(action in ("resolve-cdec", "complete-cdec") and oid(source) == env["GITHUB_WORKFLOW_SHA"] == env["GITHUB_SHA"]
          and actor == str(event["sender"]["id"]) == env["GITHUB_ACTOR_ID"]
          and re.fullmatch("[0-9]{1,10}", expiry), "Unbound recovery decision")
    owner = dict(feed="swe", attempt=1, run=int(run), job=int(job), source=oid(origin))
    def interlock(api):
        check(time.time() < int(expiry) and api("GET","actions/workflows/288862661")["state"] == "disabled_manually"
              and api("GET","actions/workflows/437830969")["state"] == "active", "Recovery revoked or expired")
    if completion:
        api = recovery_step("repository", LiveAPI, env["GH_TOKEN"], recovery_reader=True)
        store = GitRecord(api)
        recovery_step("ruleset", verify_rules, api, int(env["CDEC_RULESET_ID"]), env["CDEC_RULESET_VERSION"])
    else:
        api, store = writer_store(env, before_ref_update=interlock)
    dispatch = recovery_step("dispatch-run", api, "GET", f"actions/runs/{env['GITHUB_RUN_ID']}/attempts/1")
    check(dispatch["event"] == "workflow_dispatch" and dispatch["workflow_id"] == RECOVERY_ID
          and dispatch["path"] == RECOVERY_WORKFLOW and str(dispatch["id"]) == env["GITHUB_RUN_ID"]
          and dispatch["repository"]["id"] == dispatch["head_repository"]["id"] == REPO_ID
          and dispatch["head_branch"] == "main" and dispatch["head_sha"] == source and dispatch["run_attempt"] == 1
          and str(dispatch["run_number"]) == slot
          and str(dispatch["actor"]["id"]) == str(dispatch["triggering_actor"]["id"]) == actor
          and dispatch["status"] == "in_progress" and utc(dispatch["created_at"]) <= time.time()
          < int(expiry) <= utc(dispatch["created_at"]) + 3600, "Invalid recovery window")
    recovery_step("workflow-fence", interlock, api)
    target = oid(fields[13]) if completion else oid(expected)
    check(recovery_step("protected-tip", store.tip) == target, "Stale recovery decision")
    evidence_source = source
    if completion:
        evidence_source = recovery_step("original-decision", interrupted_decision, store, fields, dispatch)
    record, (aid, job_graph, rows) = recovery_step(
        "spending-evidence", recovery_ledger, store, {"GITHUB_SHA": evidence_source}, owner, oid(ticket),
        oid(expected), completion)
    check(record["spent_sha256"] == digest and aid == int(artifact) and job_graph == graph, "Wrong recovery evidence")
    # This decision covers CDEC only. NRCS gates its own authenticated ledger rows.
    for provider, _, status, _, backoff, _ in rows:
        if provider == "CDEC":
            check(status not in (401,403) and not 300 <= status < 400
                  and (status != 429 or type(backoff) is int) and (backoff in ("unknown","none") or
                  (type(backoff) is int and backoff <= time.time())), "Known CDEC restriction")
    _, owned = recovery_step("ownership", store.read_commit, ticket)
    check(owned == dict(scope=CLEAR["scope"], state="owned", owner=owner), "Wrong recovery owner")
    if completion:
        commit, actual = recovery_step("accounting-parent", store.read_commit, oid(expected))
        check(actual == record and [p["sha"] for p in commit["parents"]] == [ticket],
              "Wrong completion accounting")
        recovery_step("final-fence", interlock, api)
        recovery_step("final-readback", confirm_completion_tip, store, target)
        recovery_step("attestation-output", output, "recovered", target)
        return
    if expected == ticket:
        expected = store.replace(ticket, record)
    commit, actual = store.read_commit(expected)
    check(actual == record and [p["sha"] for p in commit["parents"]] == [ticket]
          and store.tip() == expected, "Stale failure disposition")
    store.prefix = "Recover CDEC " + env["GITHUB_RUN_ID"] + " "
    child = store.replace(expected, CLEAR)
    # replace verified the committed parent/tree and read the new record back.
    output("recovered", child)



def available_evidence(store, rev, state, root, previous, incident_child=None):
    """An ordinary foreign forward commit cannot clear a hold or shorten its expiry."""
    commit, exact = store.read_commit(rev)
    check(public_state(exact) == state, "Changed permissive state")
    if incident_child and rev == oid(incident_child):
        incident_release(store, rev)
        return
    if root is not None and rev == oid(root):
        check(commit["parents"] == [] and state == CLEAR, "Unverified initial record")
        return
    parents = commit["parents"]
    check(len(parents) == 1, "Unexpected permissive control parent")
    ticket = oid(parents[0]["sha"])
    owned, prior = store.read_commit(ticket)
    public_state(prior)
    if prior["state"] == "unresolved":
        verify_reviewed_child(store, rev, commit, state, ticket, prior)
        return
    check(prior["state"] == "owned" and len(owned["parents"]) == 1, "Unauthenticated control release")
    evidence = previous(prior["owner"],ticket)
    check(evidence is not None, "Missing collector attestation")
    raw, result = evidence
    check(raw == encode({"ticket":ticket,"record":state}).decode().strip()
          and (result in ("success","phase_complete") or (result == "failure" and state["state"] == "hold")),
          "Control release differs from independently authenticated evidence")


def authenticator(api, env):
    def authenticate(store, rev, state):
        verify_rules(api,int(env["CDEC_RULESET_ID"]),env["CDEC_RULESET_VERSION"])
        available_evidence(store, rev, state, env["CDEC_ROOT"],
                           lambda owner,ticket: recorded_outcome(api,env,owner,ticket), env.get("SWE410_RELEASE"))
    return authenticate


def control(env):
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
    if env["GITHUB_EVENT_NAME"] == "workflow_dispatch":
        check(bool(env.get("SWE_RECOVERY")), "Missing exact-ticket recovery authority")
        recovery_step("dispatch-decision", recover_failed, env, event)
        return
    parent = producer_context(env, event)
    kind, _, _ = event_context(parent)
    seconds = int(env["CDEC_WAIT_SECONDS"])
    check(0 < seconds <= 3300, "Invalid controller timeout")
    end = time.monotonic() + seconds
    check(kind != "swe" or not env.get("SWE410_APPLY"), "Unexpected controller event")
    receive = kind == "swe" and bool(env.get("CDEC_RECEIVE_RULE"))
    api, store = writer_store(env, receive=receive)
    ticket = owner = None
    inspected = None
    rule = ""
    run_identity = {}
    def poll(method,path):
        if path.endswith("/attempts/1"):
            if path not in run_identity:
                run_identity[path] = api(method,path)
            return run_identity[path]
        return api(method,path)
    while time.monotonic() < end:
        job = checked_attempt(poll, parent, terminal=True)
        if job is not None:
            current = owner_for(parent, job)
            if ticket is None:
                if job["status"] == "completed":
                    return  # no claim made and no authorization to release
                if job["status"] == "in_progress" and any(
                        step["name"] == BUILD[kind] and step["status"] == "in_progress" for step in job["steps"]
                ):
                    expected = store.tip()
                    if receive and inspected != expected:
                        # Cache only the immutable tip's marker choice. Reauthenticate on demand.
                        _, value = store.read_commit(expected)
                        rule = env["CDEC_RECEIVE_RULE"] if value["state"] == "unresolved" else ""
                        inspected = expected
                    if demand(api, current, expected, job, time.time(), rule):
                        fresh = checked_attempt(api, parent)
                        check(fresh and fresh["id"] == job["id"] and fresh["status"] == "in_progress",
                              "Collector ended before ownership")
                        if kind == "proof":
                            root, value = store.read_commit(expected)
                            check(expected == oid(env["CDEC_ROOT"]) and root["parents"] == []
                                  and value == CLEAR, "Qualification must descend from the authorized seed")
                        if rule:
                            ticket = receive_claim(store, env, parent, current, expected, rule)
                        else:
                            ticket = claim_waiting(store, current, int(time.time()), expected, authenticator(api, env))
                        owner = current
            else:
                check(current == owner, "Acquisition owner changed")
                if kind == "swe":
                    binding = component_marker(job)
                    if binding:
                        check(binding[0] == ticket, "Component ticket differs from controller claim")
                        child = account_component(store, env, owner, ticket, binding[1], job)
                        output("accounted", child)
                        return
                outcome = phase_receipt(api, kind, owner, ticket, job)
                if outcome is not None:
                    raw, result = outcome
                    finish_owned(store, owner, ticket, raw, result, int(time.time()))
                    return
                if kind == "swe" and job["status"] == "completed" and job["conclusion"] == "failure":
                    if api("GET", f"actions/runs/{owner['run']}/attempts/1")["status"] != "completed":
                        time.sleep(3)
                        continue
                    record, _ = failure_evidence(api, env, owner, ticket)
                    check(store.read() == (ticket, dict(scope=CLEAR["scope"], state="owned", owner=owner)),
                          "Stale failed owner")
                    store.replace(ticket, record)
                    return
                check(job["status"] != "completed", "Interrupted owner; durable reconciliation required")
        time.sleep(15)
    raise Hold("Controller deadline reached")


def terminal_committed(store, ticket, owner, record):
    tip = store.tip()
    # A fast successor can start after a valid expiry. Verify the original direct child.
    for _ in range(8):
        if tip == ticket:
            return False
        commit, actual = store.read_commit(tip)
        public_state(actual)
        parents = commit["parents"]
        check(len(parents) == 1, "Unbound control history")
        parent = oid(parents[0]["sha"])
        if parent == ticket:
            _, prior = store.read_commit(ticket)
            check(prior == {"state":"owned","scope":CLEAR["scope"],"owner":owner}
                  and actual == record, "Control readback disagrees with collector")
            return True
        tip = parent
    raise Hold("Receipt exceeds bounded control history")


def acknowledge(env):
    kind, _, _ = event_context(env)
    api = LiveAPI(env["GH_TOKEN"])
    job = checked_attempt(api,env)
    check(job and job["status"] == "in_progress" and env["GITHUB_JOB"] == "prepare-candidate",
          "Unexpected readback job")
    owner = owner_for(env, job)
    label = env["CDEC_MARKER"]
    ticket = oid(label.split(" ")[0])
    raw = decode_label(owner,ticket,label)
    record = json.loads(raw)["record"]
    end = time.monotonic()+90
    store = GitRecord(api)
    while time.monotonic() < end:
        if terminal_committed(store,ticket,owner,record):
            if kind == "proof":
                check(record["state"] == "hold" and record["http_status"] == 429
                      and record["until"] == record["observed"] + 60, "Unexpected proof terminal")
            else:
                check(record == CLEAR, "CDEC backoff recorded")
            return
        time.sleep(3)
    raise Hold("Independent durable acknowledgement unavailable")


def record_output(raw):
    output("marker", terminal_label(raw))


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["control"]:
            control(os.environ)
        elif sys.argv[1:] == ["ack"]:
            acknowledge(os.environ)
        elif sys.argv[1:] == ["build"]:
            event_context(os.environ)
            build(os.environ)
        else:
            raise Hold("Unsupported entry point")
    except Exception as exc:
        sys.exit("CDEC control refused (" + type(exc).__name__ + ")")
