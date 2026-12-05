"""Hosted-boundary commands for the separate read-only preparation and trusted Live jobs."""
import hashlib
import json
import os
from pathlib import Path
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


def marker(owner, expected):
    return f"cdec-ready-{owner['run']}-{owner['attempt']}-{owner['job']}-{oid(expected)}"


def demand(api, owner, expected, job, now):
    """The marker only requests a claim. It cannot clear or modify an owned record."""
    name = marker(owner, expected)
    page = api("GET", f"actions/runs/{owner['run']}/artifacts?per_page=100&name={name}")
    rows = page["artifacts"]
    check(page["total_count"] == len(rows) <= 1, "Ambiguous demand")
    if not rows:
        return False
    row = rows[0]
    verify_artifact(row, name, owner)
    check(utc(job["started_at"]) <= utc(row["created_at"]) <= now
          and now - utc(row["created_at"]) < READY_MAX_AGE, "Expired or unbound demand")
    return True


def verify_artifact(row, name, owner):
    r = row["workflow_run"]
    check(row["name"] == name and row["expired"] is False and row["size_in_bytes"] == 6
          and row["digest"] == "sha256:" + READY_DIGEST and r["id"] == owner["run"]
          and r["repository_id"] == REPO_ID and r["head_repository_id"] == REPO_ID
          and r["head_branch"] == "main" and r["head_sha"] == owner["source"],
          "Unbound immutable signal")


READY_DIGEST = hashlib.sha256(b"READY\n").hexdigest()


def writer_store(env, before_ref_update=None):
    api = LiveAPI(env["GH_TOKEN"], writer=True)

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
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as f:
        f.write(name + "=" + value + "\n")


def prepare_store(env, send_signal, save_terminal):
    check(env["GITHUB_JOB"] == "prepare-candidate", "Unexpected prepare job")
    api = LiveAPI(env["GH_TOKEN"])
    job = checked_attempt(api, env)
    check(job and job["status"] == "in_progress", "Prepare job is not active")
    owner = owner_for(env, job)
    store = CollectorRecord(GitRecord(api), owner, lambda tip: send_signal(marker(owner, tip)), save_terminal,
                            authenticator(api, env))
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
    # Credentials, identity, return status, reservation order and publication of
    # this receipt belong to the supervisor. The receipt never releases a ticket.
    record = dict(version=1, owner=session.owner, exit=rc, transfers=session.spend,
                  control_refused=session.failed, accounting_error=session.accounting_error,
                  ticket=store.ticket, disposition=getattr(store,"final",None))
    upload_ready(spend_name(session.owner), env, encode(record), days=35)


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
                               pipe_group=os.getgid(), failed_exit=(lambda session, rc: retain_failed_swe(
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
            item = cache[current][part]
            final = index == len(parts)-1
            folder = not final or path == ".github/actions/cdec-controlled-build"
            check((item["type"],item["mode"]) == (("tree","040000") if folder else ("blob","100644")),
                  "Unexpected executable mode")
            current = oid(item["sha"])
        result[path] = current
    return result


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
    if kind != "proof" and owner["source"] != env["GITHUB_SHA"]:
        check(source_identity(api,owner["source"],paths) == source_identity(api,env["GITHUB_SHA"],paths),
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


def reconcile_swe410(env, event):
    workflow = ".github/workflows/cdec-live-control.yml"
    check(env["GITHUB_EVENT_NAME"] == "workflow_dispatch" and env["CDEC_MODE"] == "production"
          and env["GITHUB_JOB"] == "control" and env["GITHUB_ACTIONS"] == "true"
          and env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_REPOSITORY_ID"] == str(REPO_ID)
          and env["GITHUB_REF_TYPE"] == "branch" and env["GITHUB_REF"] == "refs/heads/main"
          and env["GITHUB_WORKFLOW_REF"] == REPO + "/" + workflow + "@refs/heads/main"
          and env["GITHUB_RUN_ATTEMPT"] == "1" and event["repository"]["id"] == REPO_ID,
          "Unexpected controller event")
    decision = env.get("SWE410_APPLY", "")
    check(decision and event["inputs"] == {"swe410_decision": decision}
          and env.get("SWE410_CLEARANCE_ABSENT") == "true" and not env.get("SWE410_RELEASE")
          and env.get("SHARED_PROVIDER_HOLD") == "false", "Unbound or expired SWE410 decision")
    parts = decision.split("/")
    check(len(parts) == 5, "Unbound or expired SWE410 decision")
    action, source, actor, expiry, ticket = parts
    check(action == "manual-release-unknown" and oid(source) == env["GITHUB_WORKFLOW_SHA"] == env["GITHUB_SHA"]
          and actor.isascii() and actor.isdecimal() and actor == env["GITHUB_ACTOR_ID"] == str(event["sender"]["id"])
          and ticket == SWE410_TICKET and 1 <= len(expiry) <= 10 and expiry.isascii() and expiry.isdecimal(),
          "Unbound or expired SWE410 decision")
    expires = int(expiry)

    def require_paused(api):
        # The operator keeps the clearance absent throughout the transaction.
        # Check the live workflow interlock again immediately before the ref PATCH.
        swe = api("GET", "actions/workflows/288862661")
        check(swe["id"] == WORKFLOW_IDS["swe"] and swe["path"] == PATHS["swe"]
              and swe["state"] == "disabled_manually" and time.time() < expires,
              "Unbound or expired SWE410 decision")

    api, store = writer_store(env, before_ref_update=require_paused)
    run = api("GET", "actions/runs/" + env["GITHUB_RUN_ID"] + "/attempts/1")
    created = utc(run["created_at"])
    check(run["repository"]["id"] == run["head_repository"]["id"] == REPO_ID
          and run["workflow_id"] == 437830969 and run["path"] == workflow
          and run["event"] == "workflow_dispatch" and run["head_branch"] == "main"
          and run["head_sha"] == source and str(run["id"]) == env["GITHUB_RUN_ID"]
          and str(run["actor"]["id"]) == str(run["triggering_actor"]["id"]) == actor
          and run["run_attempt"] == 1 and run["status"] == "in_progress"
          and created <= time.time() < expires <= created + 3600, "Unauthenticated or closed run")
    require_paused(api)
    old = api("GET","actions/runs/47474611402/attempts/1")
    check(old["repository"]["id"] == old["head_repository"]["id"] == REPO_ID
          and old["event"] == "schedule" and old["head_branch"] == "main" and old["path"] == PATHS["swe"]
          and old["run_number"] == 410 and old["head_sha"] == SWE410_OWNER["source"] and old["id"] == SWE410_OWNER["run"]
          and old["workflow_id"] == WORKFLOW_IDS["swe"] and old["run_attempt"] == 1
          and old["status"] == "completed" and old["conclusion"] == "failure", "Wrong SWE410 run")
    page = api("GET","actions/runs/47474611402/attempts/1/jobs?per_page=100")
    check(page["total_count"] == len(page["jobs"]) == 2 and incident_graph(page["jobs"]) == SWE410_GRAPH
          and all(j["run_id"] == old["id"] and j["run_attempt"] == 1 and j["head_sha"] == old["head_sha"]
                  and j["status"] == "completed" for j in page["jobs"]), "Wrong SWE410 jobs")
    incident_ticket(store)
    check(store.tip() == ticket and time.time() < expires, "Stale SWE410 decision")
    child = store.replace(ticket,CLEAR)
    incident_release(store,child)
    print("SWE410 retrospective release " + child,flush=True)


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
        reconcile_swe410(env, event)
        return
    parent = producer_context(env, event)
    kind, _, _ = event_context(parent)
    seconds = int(env["CDEC_WAIT_SECONDS"])
    check(0 < seconds <= 3300, "Invalid controller timeout")
    end = time.monotonic() + seconds
    check(kind != "swe" or not env.get("SWE410_APPLY"), "Unexpected controller event")
    api, store = writer_store(env)
    ticket = owner = None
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
                    if demand(api, current, expected, job, time.time()):
                        fresh = checked_attempt(api, parent)
                        check(fresh and fresh["id"] == job["id"] and fresh["status"] == "in_progress",
                              "Collector ended before ownership")
                        if kind == "proof":
                            root, value = store.read_commit(expected)
                            check(expected == oid(env["CDEC_ROOT"]) and root["parents"] == []
                                  and value == CLEAR, "Qualification must descend from the authorized seed")
                        ticket = claim_waiting(store, current, int(time.time()), expected, authenticator(api, env))
                        owner = current
            else:
                check(current == owner, "Acquisition owner changed")
                outcome = phase_receipt(api, kind, owner, ticket, job)
                if outcome is not None:
                    raw, result = outcome
                    finish_owned(store, owner, ticket, raw, result, int(time.time()))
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
