#!/usr/bin/env python3
"""Manual and scheduled SCAN admission. The guard makes no provider requests."""
from __future__ import annotations
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
from typing import NamedTuple
import re
import shutil
import stat
import subprocess
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

REPOSITORY = "dbo99/brim-live-data-feeds"
REPOSITORY_ID = 1247282299
WORKFLOW_ID = 287560809
WORKFLOW = ".github/workflows/build-scan-soil-moisture-latest.yml"
PILOT_DATES = tuple(dt.date(2026, 11, d) for d in range(13, 20))
EXPIRY = dt.datetime(2026, 11, 20, 8, tzinfo=dt.timezone.utc)
MANUAL_EXPIRY = dt.datetime(2026, 11, 12, 7, 59, 59, tzinfo=dt.timezone.utc)
# Reserve the existing transport's single possible EOF-probe byte INSIDE each
# approved decoded-body ceiling. No retries: one GET and one POST per station/calendar-year.
BUDGETS = dict(SCAN_HTTP_MAX_REQUESTS=87, SCAN_HTTP_RESPONSE_BYTES=2097151,
               SCAN_HTTP_TOTAL_BYTES=182452223, SCAN_HTTP_CAMPAIGN_SECONDS=1200,
               SCAN_FETCH_TIMEOUT_SEC=20)
CODE_PATHS = (
    WORKFLOW, "scripts/scan_operational_guard.py", "scripts/run_scan_operational.R",
    "scripts/run_scan_operational.py",
    "scripts/build_scan_soil_moisture_latest.R", "scripts/soil_moisture/scan_metered_http.R",
    "scripts/soil_moisture/scan_nwcc_compat.R", "scripts/main_publisher.py",
    "scripts/scan_soil_moisture_publisher.py", "scripts/configure_apt_mirror_order.sh",
    ".github/actions/setup-r-hardened/action.yml",
    "tests/soil_moisture/hosted_runtime_lock.json",
    "tests/soil_moisture/run_sms_hosted_qualification.py",
    "tests/soil_moisture/run_scan_operational_qualification.py",
    "tests/soil_moisture/run_scan_operational_qualification.sh",
    "tests/soil_moisture/test_scan_native_timeout.R",
    "tests/soil_moisture/test_scan_metered_http.R",
    "tests/soil_moisture/test_scan_nwcc_compat.R",
    "tests/soil_moisture/scan_http_fixture_server.py",
    "data/input/scan_station_index.csv", "data/input/scan_depth_style.csv",
    "data/input/scan_sms_waterday_percentiles.csv",
)
ROSTER_SHA = "25aff0d1468f20c80b4a7b89b5ff3c733a1e57c61d6086385d296a04fc0e1e5d"

class Refused(Exception):
    pass

def require(ok, reason):
    if not ok:
        raise Refused(reason)

def stamp(value):
    require(isinstance(value, str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value)), "INVALID_CLOCK")
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))

def code_pins(root):
    pins = {}
    for name in CODE_PATHS:
        p = root / name
        require(not any(x.is_symlink() for x in [p, *p.parents]), "LINKED_CODE")
        s = p.stat()
        require(stat.S_ISREG(s.st_mode) and s.st_size <= 8 * 1024**2, "INVALID_CODE_FILE")
        pins[name] = hashlib.sha256(p.read_bytes()).hexdigest()
    require(pins["data/input/scan_station_index.csv"] == ROSTER_SHA, "ROSTER_CHANGED")
    return pins

def runtime_signature(value):
    require(value.get("R") == "4.6.1", "RUNTIME_R_CHANGED")
    selected = value["selected"]
    for name, version in {"soilDB":"2.9.2", "httr":"1.4.9", "curl":"8.1.0"}.items():
        require(selected[name]["version"] == version, "RUNTIME_PACKAGE_CHANGED")
    stable = {"R":value["R"], "selected":selected,
              "reused_platform_packages":value["reused_platform_packages"]}
    return hashlib.sha256(json.dumps(stable, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

RENEWABLE = "scan-finite-2"
PACIFIC = ZoneInfo("America/Los_Angeles")
DAY = dt.timedelta(days=1)
LEGACY_HISTORY = f"actions/workflows/{WORKFLOW_ID}/runs?created=2026-11-11..2026-11-20&per_page=100"


def date_value(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value), "INVALID_DATE")
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise Refused("INVALID_DATE") from None


def operating_day(run):
    return stamp(run["created_at"]).astimezone(PACIFIC).date()


def scheduled_window(day, minutes):
    start = dt.datetime.combine(day, dt.time(14, 30), dt.timezone.utc)
    end = start + dt.timedelta(minutes=minutes)
    return start, end, end + dt.timedelta(minutes=15)


def supported_cutoff(day):
    cutoff = day-DAY
    wy_start = dt.date(day.year if day.month >= 10 else day.year-1, 10, 1)
    require(cutoff >= wy_start, "CUTOFF_PRECEDES_CURRENT_WY")
    return cutoff


def request_plan(root, cutoff):
    """Physical request order for the pinned single-canary, no-retry builder."""
    raw = (root / "data/input/scan_station_index.csv").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == ROSTER_SHA, "ROSTER_CHANGED")
    sites = [row["site_code"] for row in csv.DictReader(raw.decode().splitlines())]
    end = date_value(cutoff)
    first_year = end.year if end.month >= 10 else end.year - 1
    pairs = [f"{site}/{year}" for site in sites for year in range(first_year, end.year + 1)]
    # The workflow probes station 2218 in the newest year, then the builder
    # anti-joins that successful canary out of its ordered station/year grid.
    canary = f"2218/{end.year}"
    pairs.remove(canary)
    return ["GET", canary, *pairs]


def calendar(policy, event):
    """Derive a small GitHub UTC date range from the actual approved slots."""
    require(policy.get("approved") is True and policy.get("acquire_only") is False, "NO_FINITE_POLICY")
    if event == "workflow_dispatch":
        require(policy.get("kind") == "manual", "WRONG_EVENT")
        start, end, release = (stamp(policy[k]) for k in ("not_before_utc", "not_after_utc", "release_not_after_utc"))
        require(start < end <= release <= start + dt.timedelta(hours=4), "INVALID_MANUAL_WINDOW")
        require(type(policy.get("predecessor_run_id")) is int and policy["predecessor_run_id"] > 0, "INVALID_PREDECESSOR")
        day = start.astimezone(PACIFIC).date()
        require((release-dt.timedelta(microseconds=1)).astimezone(PACIFIC).date() == day and
                date_value(policy["source_cutoff_date"]) == supported_cutoff(day), "WRONG_CUTOFF")
        return [day], start, release
    require(event == "schedule" and policy.get("kind") == "daily", "WRONG_EVENT")
    values = policy.get("dates")
    require(type(values) is list and 1 <= len(values) <= 7, "UNBOUNDED_DAILY_SLOTS")
    days = [date_value(value) for value in values]
    require(all(b == a+DAY for a,b in zip(days, days[1:])), "NONCONSECUTIVE_SLOTS")
    for day in days:
        supported_cutoff(day)
    minutes = policy.get("window_minutes")
    require(type(minutes) is int and 150 <= minutes <= 840, "INVALID_DAILY_WINDOW")
    start = scheduled_window(days[0], minutes)[0]
    release = scheduled_window(days[-1], minutes)[2]
    require(stamp(policy["expires_utc"]) == release, "WRONG_DAILY_EXPIRY")
    for key in ("manual_run_id", "predecessor_run_id"):
        require(type(policy.get(key)) is int and policy[key] > 0, "INVALID_PREDECESSOR")
    require(isinstance(policy.get("manual_source_sha"), str) and re.fullmatch(r"[0-9a-f]{40}",policy["manual_source_sha"]),
            "WRONG_MANUAL_SOURCE")
    return days, start, release


def history_path(days, *, recovery=False):
    # A named manual recovery may need intervening cron evidence from the past week.
    first = days[0] - (7 if recovery else 1) * DAY
    return (f"actions/workflows/{WORKFLOW_ID}/runs?created="
            f"{first}..{days[-1]+DAY}&per_page=100")


def complete_history(response, key):
    rows = response[key]
    require(type(rows) is list and type(response["total_count"]) is int and
            response["total_count"] == len(rows) <= 100 and
            len({row["id"] for row in rows}) == len(rows), "INCOMPLETE_RUN_HISTORY")
    return rows


# Each reviewed archive binds the original policy digest and the ADMITTED and
# NOT_RUN receipts. Only these exact manual runs may fail after initial admission.
RUN167_ID = 46102614945
RUN167_SOURCE = "c7d2e95ee7388fa095c1746e98f04f3e8232d256"
RUN167_SUPERVISOR_BLOB = "d94b0f9d4c30c09024b7a3c3865bc777fff38bf2"
RUN167_ARTIFACTS = f"actions/runs/{RUN167_ID}/artifacts?per_page=100"
RUN167_DIGEST = "sha256:0b2124d1cfba6b37a673c0d03095b2dbc25bd4287992fc2caa367714e0a01a08"
RUN170_ID = 46352577778
RUN170_ARTIFACTS = f"actions/runs/{RUN170_ID}/artifacts?per_page=100"
PR82_GUARD_BLOB = "cd76e0c1485c7e5dfc251b3a3033642e8e97b333"


class ProvisioningRefusal(NamedTuple):
    number: int
    source: str
    supervisor_blob: str
    guard_blob: str
    jobs: dict[str, int]
    artifacts_path: str
    artifact_id: int
    size: int
    digest: str


PROVISIONING_REFUSALS = {
    RUN167_ID: ProvisioningRefusal(
        167, RUN167_SOURCE, RUN167_SUPERVISOR_BLOB, "08826f11600a6052dfbc00e2c9e685b25d898c3f",
        {"prepare-candidate": 140848239270, "refuse-private-acquisition": 140848240374,
         "publish-to-main": 140849134424},
        RUN167_ARTIFACTS, 15245777656, 850,
        RUN167_DIGEST),
    RUN170_ID: ProvisioningRefusal(
        170, "c3f5c5ed2d3a85e9f035c5758178b8fd4f2d2321", "b7604061866eba3444b3368d45c13d6f13d9ff5a",
        PR82_GUARD_BLOB,
        {"prepare-candidate": 141629246221, "refuse-private-acquisition": 141629282844,
         "publish-to-main": 141630509220},
        RUN170_ARTIFACTS, 15346942706, 851,
        "sha256:b9ad8fbb81cdc7c940edf3f7d18f098b305df31f1121157e628928f486de986b"),
}


def require_provisioning_control(run_id, refusal):
    rows = complete_history(github(refusal.artifacts_path), "artifacts")
    require(len(rows) == 1, "PRIOR_CONTROL_UNPROVED")
    record = rows[0]
    require(record["id"] == refusal.artifact_id and record["name"] == f"scan-control-{run_id}-1"
            and record["expired"] is False and record["size_in_bytes"] == refusal.size
            and record["digest"] == refusal.digest, "PRIOR_CONTROL_UNPROVED")
    origin = record["workflow_run"]
    require(origin["id"] == run_id and origin["head_sha"] == refusal.source
            and origin["head_branch"] == "main" and origin["repository_id"] == REPOSITORY_ID
            and origin["head_repository_id"] == REPOSITORY_ID, "WRONG_PRIOR_CONTROL")


def initial_refusal(root, run, *, recovery_event=None):
    """Prove that the named terminal job never entered the spending path."""
    expected_event = recovery_event or "schedule"
    require(run["workflow_id"] == WORKFLOW_ID and run["repository"]["id"] == REPOSITORY_ID and
            run["event"] == expected_event and run["head_branch"] == "main" and
            run["run_attempt"] == 1 and run["status"] == "completed" and run["conclusion"] == "failure",
            "PRIOR_SPEND_OR_UNKNOWN")
    source = run["head_sha"]
    require(isinstance(source,str) and re.fullmatch(r"[0-9a-f]{40}",source), "WRONG_HISTORY_SOURCE")
    refusal = PROVISIONING_REFUSALS.get(run["id"])
    if refusal:
        require(recovery_event == "workflow_dispatch" and run["run_number"] == refusal.number
                and source == refusal.source and run["path"] == WORKFLOW
                and run["head_repository"]["id"] == REPOSITORY_ID, "WRONG_RECOVERY_PREDECESSOR")
        require(subprocess.run(["git", "merge-base", "--is-ancestor", source, "HEAD"],
                               cwd=root, timeout=5).returncode == 0, "UNKNOWN_PRIOR_ADMISSION_CODE")

    def blob(rev, path):
        return subprocess.check_output(["git","rev-parse","--verify",f"{rev}:{path}"],cwd=root,text=True,timeout=5).strip()
    require(blob(source, WORKFLOW) == blob("HEAD", WORKFLOW), "UNKNOWN_PRIOR_ADMISSION_CODE")
    trusted = {blob("HEAD", "scripts/scan_operational_guard.py"), "6be892b42888ee191d19c57c05097c927765df1d"}
    # The former PR74 guard was the current guard for the accepted cron proofs.
    trusted.add("08826f11600a6052dfbc00e2c9e685b25d898c3f")
    if recovery_event:
        trusted.add("b45021394fc3a1d00456ba0a18c8712e1b7493a3")  # reviewed PR68 guard
    if refusal:
        trusted = {refusal.guard_blob}
    elif recovery_event == "schedule":
        # Keep the reviewed guard for out-of-campaign crons across this transition.
        trusted.add(PR82_GUARD_BLOB)
    supervisor_path = "scripts/run_scan_operational.py"
    expected_supervisor = refusal.supervisor_blob if refusal else blob("HEAD", supervisor_path)
    require(blob(source, "scripts/scan_operational_guard.py") in trusted and
            blob(source, supervisor_path) == expected_supervisor,
            "UNKNOWN_PRIOR_ADMISSION_CODE")
    jobs = complete_history(github(f"actions/runs/{run['id']}/jobs?filter=all&per_page=100"), "jobs")
    require(all(j["run_id"] == run["id"] and j["run_attempt"] == 1 and
                j["head_sha"] == source and j["head_branch"] == "main" and j["status"] == "completed"
                for j in jobs), "WRONG_PRIOR_JOB")
    by_name = {j["name"]: j for j in jobs}
    require(len(jobs) == 3 and set(by_name) == {
        "prepare-candidate", "refuse-private-acquisition", "publish-to-main"
    }, "PRIOR_SPEND_OR_UNKNOWN")
    for name in ("refuse-private-acquisition", "publish-to-main"):
        require(by_name[name]["conclusion"] == "skipped" and by_name[name]["steps"] == [],
                "PRIOR_SPEND_OR_UNKNOWN")

    prepare = by_name["prepare-candidate"]
    steps = prepare["steps"]
    require(prepare["conclusion"] == "failure" and
            all(s["status"] == "completed" and type(s["number"]) is int and s["number"] > 0
                for s in steps), "PRIOR_SPEND_OR_UNKNOWN")
    numbers = [s["number"] for s in steps]
    require(numbers == sorted(set(numbers)), "PRIOR_SPEND_OR_UNKNOWN")
    results = [(s["name"], s["conclusion"]) for s in steps]
    setup = ("Prefer Canonical Ubuntu APT mirror with Azure fallback", "Set up R",
             "Provision the supported bounded SCAN runtime")
    if refusal:
        require({j["name"]: j["id"] for j in jobs} == refusal.jobs, "WRONG_PRIOR_JOB")
        require(numbers == [*range(1, 16), 30, 31] and results[:6] == [
            ("Set up job", "success"), ("Check out source event", "success"),
            ("Require finite manual or scheduled admission", "success"),
            (setup[0], "success"), (setup[1], "success"), (setup[2], "failure"),
        ], "PRIOR_SPEND_OR_UNKNOWN")
    else:
        require(results[:1] == [("Set up job", "success")] and results[1:3] in (
            [("Check out source event", "success"), ("Require finite manual or scheduled admission", "failure")],
            [("Check out source event", "failure"), ("Require finite manual or scheduled admission", "skipped")],
        ), "PRIOR_SPEND_OR_UNKNOWN")
        if recovery_event == "workflow_dispatch":
            require(results[1:3] == [("Check out source event", "success"),
                                     ("Require finite manual or scheduled admission", "failure")],
                    "PRIOR_SPEND_OR_UNKNOWN")
        require(results[3:6] == [(name, "skipped") for name in setup], "PRIOR_SPEND_OR_UNKNOWN")
    skipped = (
        "Qualify actual Linux SCAN runtime without external egress",
        "Prepare isolated SCAN candidate directory",
        "Recheck admission and reserve this campaign once",
        "Build SCAN soil moisture latest feed",
        "Validate SCAN candidate",
        "Describe SCAN candidate artifact",
    )
    require(results[6:] == [(name, "skipped") for name in skipped] + [
        ("Record fixed-label SCAN outcome", "failure"),
        ("Upload validated SCAN publication candidate", "skipped"),
        ("Retain bounded SCAN control and accounting receipts", "success"),
        ("Post Check out source event", "success"),
        ("Complete job", "success"),
    ], "PRIOR_SPEND_OR_UNKNOWN")
    if refusal:
        require_provisioning_control(run["id"], refusal)


def manual_recovery(root, recovery, env, anchor, outside, start):
    """Credit only the reviewed failed manual and individually excluded cron events."""
    fields = {"run_number", "source_sha", "out_of_campaign_run_ids", "daily_policy_sha256"}
    require(type(recovery) is dict and set(recovery) == fields, "INVALID_MANUAL_RECOVERY")
    require(type(recovery["run_number"]) is int and anchor["run_number"] == recovery["run_number"] and
            anchor["head_sha"] == recovery["source_sha"] and stamp(anchor["created_at"]) < start,
            "WRONG_RECOVERY_PREDECESSOR")
    ids = recovery["out_of_campaign_run_ids"]
    ordered = sorted(outside, key=lambda row: row["run_number"])
    require(type(ids) is list and len(ids) <= 7 and all(type(i) is int for i in ids) and
            ids == [row["id"] for row in ordered], "UNREVIEWED_INTERVENING_RUN")
    raw = env.get("SCAN_DAILY_PILOT_JSON", "")
    require(0 < len(raw.encode()) <= 16384 and
            hashlib.sha256(raw.encode()).hexdigest() == recovery["daily_policy_sha256"], "DAILY_POLICY_CHANGED")
    daily = json.loads(raw)
    if daily.get("schema") == RENEWABLE:
        days, _, _ = calendar(daily, "schedule")
    else:
        require(daily.get("schema") == "scan-c13r-finite-1" and daily.get("kind") == "pilot" and
                daily.get("dates") == [day.isoformat() for day in PILOT_DATES], "UNVERIFIED_DAILY_CALENDAR")
        days = PILOT_DATES
    cron_days = [operating_day(row) for row in ordered]
    require(len(set(cron_days)) == len(cron_days) and not set(days).intersection(cron_days) and
            all(stamp(anchor["created_at"]) < stamp(row["created_at"]) < start for row in ordered),
            "PRIOR_CAMPAIGN_FAILED_OR_UNKNOWN")
    initial_refusal(root, anchor, recovery_event="workflow_dispatch")
    for row in ordered:
        initial_refusal(root, row, recovery_event="schedule")


def reviewed_merge(root, policy, head):
    """Resolve an owner-pinned PR only to its exact, already merged main commit."""
    number = policy["source_pr"]
    candidate = policy["reviewed_head_sha"]
    require(type(number) is int and number > 0 and isinstance(candidate, str) and
            re.fullmatch(r"[0-9a-f]{40}", candidate), "INVALID_MERGE_BINDING")
    pr = github(f"pulls/{number}")
    require(pr["number"] == number and pr["merged"] is True and pr["merge_commit_sha"] == head and
            pr["head"]["sha"] == candidate and pr["head"]["repo"]["id"] == REPOSITORY_ID and
            pr["base"]["ref"] == "main" and pr["base"]["repo"]["id"] == REPOSITORY_ID, "WRONG_MERGED_SOURCE")
    parents = subprocess.check_output(["git","rev-list","--parents","-1","HEAD"],cwd=root,text=True,timeout=5).split()
    require(len(parents) == 3 and parents[0] == head and parents[2] == candidate, "WRONG_MERGE_PARENTS")
    return head


def check_daily_sources(root, head, policy, manual, history):
    """Compare the commissioned code and each credited success to the current closure."""
    require(manual.get("head_sha") == policy["manual_source_sha"], "WRONG_MANUAL_SOURCE")
    sources = {policy["manual_source_sha"]}
    for run in history:
        if run["event"] == "schedule" and run["conclusion"] == "success" and (
                run["id"] == policy["predecessor_run_id"] or operating_day(run).isoformat() in policy["dates"]):
            sources.add(run["head_sha"])
    for source in sources:
        require(isinstance(source, str) and re.fullmatch(r"[0-9a-f]{40}", source) and
                subprocess.run(["git","diff","--quiet",source,head,"--",*CODE_PATHS],
                               cwd=root,timeout=10).returncode == 0, "COMMISSIONED_EXECUTABLE_CHANGED")


def run_binding(run):
    # A detail response can contain extra metadata absent from a list response.
    return tuple(run[k] for k in ("id","run_number","run_attempt","workflow_id","event","head_sha",
                                  "head_branch","created_at","status","conclusion")) + (run["repository"]["id"],)


def renewable_slot(policy, env, now, current, history, *, root, manual, predecessor):
    event = current["event"]
    days, start, release = calendar(policy, event)
    require(start <= now < release and current.get("status") == "in_progress" and
            current.get("conclusion") is None and stamp(current["created_at"]) <= now, "INACTIVE_WINDOW_OR_RUN")
    day = operating_day(current)
    require(day == now.astimezone(PACIFIC).date() and day in days, "INACTIVE_OUTSIDE_APPROVED_DATE")
    cutoff = day-DAY
    first_history_day = days[0] - (7 if "manual_recovery" in policy else 1) * DAY
    require(all(first_history_day <= stamp(r["created_at"]).date() <= days[-1]+DAY for r in history),
            "WRONG_HISTORY_RANGE")
    by_id = {r["id"]:r for r in history}
    require(len(by_id) == len(history) and run_binding(by_id[current["id"]]) == run_binding(current), "INCONSISTENT_RUN_HISTORY")
    anchor = by_id.get(policy["predecessor_run_id"], predecessor)
    require(anchor and anchor["id"] == policy["predecessor_run_id"] and anchor["head_branch"] == "main" and
            anchor["workflow_id"] == WORKFLOW_ID and anchor["repository"]["id"] == REPOSITORY_ID and
            anchor["status"] == "completed" and anchor["run_attempt"] == 1, "PREDECESSOR_UNPROVED")
    following = [r for r in history if r["run_number"] > anchor["run_number"]]
    numbers = sorted(r["run_number"] for r in following)
    require(len(numbers) == current["run_number"]-anchor["run_number"] and
            all(n == anchor["run_number"]+i for i,n in enumerate(numbers,1)), "INCOMPLETE_SUCCESSION")
    if event == "workflow_dispatch":
        end = stamp(policy["not_after_utc"])
        source = reviewed_merge(root, policy, env["GITHUB_SHA"]) if "source_pr" in policy else policy["source_sha"]
        require(start <= stamp(current["created_at"]) <= now < end and source == env["GITHUB_SHA"],
                "WRONG_MANUAL_SOURCE_OR_WINDOW")
        require(type(policy["run_number"]) is int and policy["run_number"] == current["run_number"], "WRONG_MANUAL_RUN")
        require(policy["source_cutoff_date"] == env.get("SCAN_SOURCE_CUTOFF_DATE") == cutoff.isoformat(), "WRONG_CUTOFF")
        require(not any(r["id"] != current["id"] and stamp(r["created_at"]) >= start for r in history), "COMPETING_CAMPAIGN")
        outside = [r for r in following if r["id"] != current["id"]]
        if "manual_recovery" in policy:
            manual_recovery(root, policy["manual_recovery"], env, anchor, outside, start)
            return cutoff.isoformat(), end, release
        require(operating_day(anchor) < day and all(operating_day(r) == day for r in following),
                "WRONG_MANUAL_PREDECESSOR")
        if anchor["conclusion"] != "success":
            initial_refusal(root, anchor)
    else:
        start, end, release = scheduled_window(day, policy["window_minutes"])
        require(start <= stamp(current["created_at"]) <= now < end, "DAILY_WINDOW_CLOSED")
        require(manual and manual["id"] == policy["manual_run_id"] and manual["event"] == "workflow_dispatch" and
                manual["head_sha"] == policy["manual_source_sha"] and manual["repository"]["id"] == REPOSITORY_ID and
                manual["workflow_id"] == WORKFLOW_ID and manual["head_branch"] == "main" and manual["run_attempt"] == 1 and
                manual["status"] == "completed" and manual["conclusion"] == "success", "MANUAL_HEALTH_UNPROVED")
        require(isinstance(policy["runtime_signature"], str) and re.fullmatch(r"[0-9a-f]{64}",policy["runtime_signature"]),
                "RUNTIME_UNBOUND")
        manual_anchor = anchor["id"] == manual["id"]
        require(operating_day(anchor) == days[0]-DAY and anchor["conclusion"] == "success" and
                (run_binding(anchor) == run_binding(manual) if manual_anchor else
                 anchor["event"] == "schedule" and anchor["run_number"] > manual["run_number"]),
                "PREDECESSOR_UNPROVED")
        if not manual_anchor:
            require(sum(operating_day(r) == operating_day(anchor) for r in history) == 1,
                    "DUPLICATE_PREDECESSOR_DATE")
        outside = [r for r in following if operating_day(r) == days[0]-DAY]
        require(not outside or manual_anchor, "PRIOR_CAMPAIGN_FAILED_OR_UNKNOWN")
        slots = [r for r in following if r not in outside]
        require(sorted(operating_day(r) for r in slots) == [d for d in days if d <= day] and
                all(r["event"] == "schedule" and r["head_branch"] == "main" and r["run_attempt"] == 1 for r in slots),
                "MISSING_DUPLICATE_OR_WRONG_SLOT")
        require(all(r["id"] == current["id"] or (r["status"] == "completed" and r["conclusion"] == "success")
                    for r in slots), "PRIOR_CAMPAIGN_FAILED_OR_UNKNOWN")
    require(len(outside) <= 1, "PRIOR_SPEND_OR_UNKNOWN")
    for row in outside:
        initial_refusal(root, row)
    return cutoff.isoformat(), end, release


STANDING = "scan-standing-1"
RECENT = f"actions/workflows/{WORKFLOW_ID}/runs?per_page=100"
WORKFLOW_STATE = f"actions/workflows/{WORKFLOW_ID}"
TRIGGERS = ("30 14 * * *", "43 19 * * *")
PEERS = {
    398301342: (".github/workflows/build-snotel-sms-current-wy.yml", "a62b80a24ef61f2090d2f44ece0f6fcf774f0972"),
    288862661: (".github/workflows/build-snow-pillow-latest.yml", "9191978aa54cc851db2d95089d44fe95f4881154"),
}
ACTIVE_STATES = ("requested", "waiting", "pending", "queued", "in_progress")
PREP_STEPS = (
    "Set up job", "Check out source event", "Require finite manual or scheduled admission",
    "Prefer Canonical Ubuntu APT mirror with Azure fallback", "Set up R",
    "Provision the supported bounded SCAN runtime", "Qualify actual Linux SCAN runtime without external egress",
    "Prepare isolated SCAN candidate directory", "Recheck admission and reserve this campaign once",
    "Build SCAN soil moisture latest feed", "Validate SCAN candidate", "Describe SCAN candidate artifact",
    "Record fixed-label SCAN outcome", "Upload validated SCAN publication candidate",
    "Retain bounded SCAN control and accounting receipts", "Post Check out source event", "Complete job",
)
PUBLISH_STEPS = ("Set up job", "Check out source event", "Download validated SCAN publication candidate",
                 "Reconcile and publish SCAN candidate onto current main", "Post Check out source event", "Complete job")
SUBJECT = "Update SCAN soil moisture latest feed"


def git_text(root, *args):
    return subprocess.check_output(["git", *map(str, args)], cwd=root, text=True, timeout=15).strip()


def ancestor(root, older, newer):
    require(subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=root,
                           timeout=10).returncode == 0, "UNTRUSTED_SOURCE_ANCESTRY")


def closure_matches(root, left, right):
    return not git_text(root, "diff", "--name-only", left, right, "--", *CODE_PATHS)


def live_main(root):
    # The event checkout can predate a queued publication. Fetch only public main.
    subprocess.run(["git", "fetch", "--quiet", "--no-tags", "origin", "refs/heads/main"],
                   cwd=root, timeout=45, check=True)
    return git_text(root, "rev-parse", "--verify", "FETCH_HEAD^{commit}")


def latest_generation(root, revision):
    from scan_soil_moisture_publisher import ALLOWLIST
    return git_text(root, "log", "-1", "--first-parent", "--format=%H", revision, "--", *ALLOWLIST)


def active_authority(env, digest):
    require(env.get("SCAN_NRCS_CLEARANCE") == "schedule/standing/" + digest and
            env.get("SCAN_PROVIDER_HOLD") == "false", "STANDING_CLEARANCE_OR_HOLD")
    workflow = github(WORKFLOW_STATE)
    require(workflow["id"] == WORKFLOW_ID and workflow["path"] == WORKFLOW and workflow["state"] == "active",
            "STANDING_AUTHORITY_REVOKED")


def shared_provider_available(root):
    seen = set()
    for workflow, (path, locked_blob) in PEERS.items():
        for state in ACTIVE_STATES:
            listing = github(f"actions/workflows/{workflow}/runs?per_page=100&status={state}")
            for peer in complete_history(listing, "workflow_runs"):
                require(peer["workflow_id"] == workflow and peer["path"] == path and peer["status"] == state
                        and peer["id"] not in seen and peer["run_attempt"] == 1 and peer["head_branch"] == "main"
                        and peer["event"] in ("workflow_dispatch", "schedule")
                        and peer["repository"]["id"] == peer["head_repository"]["id"] == REPOSITORY_ID
                        and re.fullmatch("[0-9a-f]{40}", peer["head_sha"]), "UNKNOWN_PROVIDER_CONTENDER")
                seen.add(peer["id"])
                require(git_text(root, "rev-parse", "--verify", peer["head_sha"] + ":" + path) == locked_blob,
                        "UNKNOWN_PROVIDER_CONTENDER")
                if state != "in_progress":
                    continue  # This exact workflow waits on the lock held by our prepare job.
                jobs = complete_history(github(f"actions/runs/{peer['id']}/jobs?filter=all&per_page=100"), "jobs")
                prep = [j for j in jobs if j["name"] == "prepare-candidate"]
                require(len(prep) == 1 and all(j["run_id"] == peer["id"] and j["run_attempt"] == 1
                        and j["head_sha"] == peer["head_sha"] for j in jobs)
                        and (prep[0]["status"] in ("queued", "pending", "waiting") or
                             (prep[0]["status"] == "completed" and prep[0]["conclusion"] in ("success", "skipped"))),
                        "SHARED_PROVIDER_BUSY_OR_UNKNOWN")


def steps_for(job, names):
    steps = job["steps"]
    nums = [s["number"] for s in steps]
    require([s["name"] for s in steps] == list(names) and nums == sorted(set(nums))
            and all(type(n) is int and n > 0 for n in nums)
            and all(s["status"] == "completed" for s in steps), "UNKNOWN_HISTORICAL_STEPS")
    return [s["conclusion"] for s in steps]


def terminal_jobs(run):
    require(run["status"] == "completed" and run["run_attempt"] == 1 and run["path"] == WORKFLOW
            and run["workflow_id"] == WORKFLOW_ID and run["head_branch"] == "main"
            and run["repository"]["id"] == run["head_repository"]["id"] == REPOSITORY_ID, "UNKNOWN_PRIOR_RUN")
    rows = complete_history(github(f"actions/runs/{run['id']}/jobs?filter=all&per_page=100"), "jobs")
    jobs = {j["name"]: j for j in rows}
    require(len(rows) == 3 and set(jobs) == {"prepare-candidate", "refuse-private-acquisition", "publish-to-main"}
            and all(j["run_id"] == run["id"] and j["run_attempt"] == 1 and j["status"] == "completed"
                    and j["head_sha"] == run["head_sha"] and j["head_branch"] == "main" for j in rows)
            and jobs["refuse-private-acquisition"]["conclusion"] == "skipped"
            and jobs["refuse-private-acquisition"]["steps"] == [], "UNKNOWN_PRIOR_JOB")
    return jobs["prepare-candidate"], jobs["publish-to-main"]


def verify_standing_history(root, run, reviewed, bootstrap_source, transition):
    """Return the charged Pacific day only for an authenticated, fully accounted failure."""
    require(run["event"] == "schedule" and re.fullmatch("[0-9a-f]{40}", run["head_sha"]), "UNKNOWN_PRIOR_RUN")
    ancestor(root, run["head_sha"], "HEAD")
    current_code = closure_matches(root, run["head_sha"], reviewed)
    prior_code = False
    if transition and not current_code and closure_matches(root, run["head_sha"], transition["reviewed_source"]):
        ancestor(root, transition["reviewed_source"], run["head_sha"])
        prior_code = True
    require(current_code or prior_code or closure_matches(root, run["head_sha"], bootstrap_source), "UNKNOWN_PRIOR_CODE")
    prepare, publish = terminal_jobs(run)
    results = steps_for(prepare, PREP_STEPS)
    require(publish["conclusion"] == "skipped" and publish["steps"] == [], "PRIOR_SPEND_OR_UNKNOWN")
    if results[8:10] == ["success", "failure"]:
        require(run["conclusion"] == prepare["conclusion"] == "failure" and
                results == ["success"]*9 + ["failure","skipped","skipped",results[12],"skipped"] + ["success"]*3,
                "PRIOR_SPEND_OR_UNKNOWN")
        artifact = original_control(run)
        day = operating_day(run)
        if prior_code:
            # The old recorder failed even for a fully accounted response. Only
            # the exact original archive reviewed for this rebind can attest it.
            require(results[12] == "failure" and transition["accounted_504"] == {
                "run_id":run["id"], "job_id":prepare["id"], "source":run["head_sha"], "day":day.isoformat(),
                "artifact_id":artifact["id"], "artifact_digest":artifact["digest"]}, "UNBOUND_SPENT_RECEIPT")
        else:
            require(current_code and results[12] == "success", "PRIOR_SPEND_OR_UNKNOWN")
        return day
    require(results[8:12] == ["skipped"] * 4 and results[13] == "skipped"
            and results[14:] == ["success"] * 3, "PRIOR_SPEND_OR_UNKNOWN")
    if run["conclusion"] == "success":
        require((current_code or prior_code) and prepare["conclusion"] == "success" and results[:3] == ["success"] * 3
                and results[3:14] == ["skipped"] * 11, "UNKNOWN_DUPLICATE_OUTCOME")
        return
    prefix = results[:8]
    require(run["conclusion"] == prepare["conclusion"] == "failure" and results[12] == "failure"
            and "failure" in prefix, "PRIOR_SPEND_OR_UNKNOWN")
    ix = prefix.index("failure")
    require(1 <= ix < 8 and prefix == ["success"] * ix + ["failure"] + ["skipped"] * (7 - ix),
            "PRIOR_SPEND_OR_UNKNOWN")
    # The reviewed graph skipped reservation itself. Require its matching original
    # control artifact receipt as well; an ambiguous reserve step is never excused.
    original_control(run)


def original_control(run):
    artifacts = complete_history(github(f"actions/runs/{run['id']}/artifacts?per_page=100"), "artifacts")
    require(len(artifacts) == 1, "MISSING_PRESPEND_CONTROL")
    artifact = artifacts[0]
    bound = artifact["workflow_run"]
    require(artifact["name"] == f"scan-control-{run['id']}-1" and artifact["expired"] is False
            and artifact["size_in_bytes"] > 0 and re.fullmatch("sha256:[0-9a-f]{64}", artifact["digest"])
            and bound["id"] == run["id"] and bound["head_sha"] == run["head_sha"]
            and bound["repository_id"] == bound["head_repository_id"] == REPOSITORY_ID, "MISSING_PRESPEND_CONTROL")
    return artifact


def bundle_digest(entries):
    from scan_soil_moisture_publisher import ALLOWLIST
    ordered = {str(path): entries[str(path)] for path in ALLOWLIST}
    require(len(entries) == len(ordered) and all(re.fullmatch("[0-9a-f]{64}", value)
            for value in ordered.values()), "UNBOUND_PRODUCT_BUNDLE")
    return hashlib.sha256(json.dumps(ordered, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def generation_anchor(root, revision, policy, digest, history):
    from scan_soil_moisture_publisher import ALLOWLIST, SUMMARY_PATH, TRACE_SUMMARY_PATH
    commit = latest_generation(root, revision)
    transition = policy.get("prior_standing", {})
    reviewed = policy["reviewed_source"]
    if commit == transition.get("generation"):
        reviewed = transition["reviewed_source"]
        digest = transition["policy_sha256"]
        ancestor(root, reviewed, policy["reviewed_source"])
    baseline = policy["predecessor_commit"]
    ancestor(root, baseline, commit)
    parents = git_text(root, "show", "-s", "--format=%P", commit).split()
    require(len(parents) == 1, "UNKNOWN_PRODUCT_PARENT")
    changed = git_text(root, "diff", "--name-only", parents[0], commit).splitlines()
    require(bool(changed) and set(changed) <= {str(p) for p in ALLOWLIST}, "UNEXPECTED_PRODUCT_CHANGE")
    subject = git_text(root, "show", "-s", "--format=%s", commit)
    if commit == baseline:
        run_id = policy["predecessor_run_id"]
        require(subject == SUBJECT, "UNKNOWN_BOOTSTRAP_PUBLICATION")
    else:
        match = re.fullmatch(re.escape(SUBJECT) + r" \(run ([1-9][0-9]*)/1\) ([0-9a-f]{64}) ([0-9a-f]{40}) ([0-9a-f]{64})", subject)
        require(match and match[2] == digest and match[3] == latest_generation(root, parents[0]),
                "UNBOUND_PRODUCT_GENERATION")
        files = {str(p): hashlib.sha256(subprocess.check_output(
            ["git", "show", f"{commit}:{p}"], cwd=root, timeout=10)).hexdigest() for p in ALLOWLIST}
        require(bundle_digest(files) == match[4], "WRONG_PUBLISHED_BYTES")
        run_id = int(match[1])
    matches = [run for run in history if run["id"] == run_id]
    require(len(matches) == 1, "PUBLICATION_OUTSIDE_AUTHENTICATED_HISTORY")
    run = matches[0]
    if commit == baseline:
        require(run["event"] == "workflow_dispatch" and run["head_sha"] == policy["predecessor_source"],
                "WRONG_BOOTSTRAP_RUN")
    else:
        require(run["event"] == "schedule" and closure_matches(root, run["head_sha"], reviewed),
                "WRONG_SUCCESSOR_SOURCE")
    ancestor(root, run["head_sha"], parents[0])
    prepare, publish = terminal_jobs(run)
    require(run["conclusion"] == prepare["conclusion"] == publish["conclusion"] == "success"
            and steps_for(prepare, PREP_STEPS) == ["success"] * len(PREP_STEPS)
            and steps_for(publish, PUBLISH_STEPS) == ["success"] * len(PUBLISH_STEPS), "UNPROVED_PUBLISHED_ACCOUNT")
    committed = dt.datetime.fromtimestamp(int(git_text(root, "show", "-s", "--format=%ct", commit)), dt.timezone.utc)
    require(stamp(run["created_at"]) <= stamp(prepare["completed_at"]) <= stamp(publish["started_at"])
            <= committed <= stamp(publish["completed_at"]), "WRONG_PUBLICATION_TIME")
    cutoff = supported_cutoff(operating_day(run))
    for path in (SUMMARY_PATH, TRACE_SUMMARY_PATH):
        require(json.loads(git_text(root, "show", f"{commit}:{path}"))["source_cutoff_date"] == cutoff.isoformat(),
                "WRONG_PUBLISHED_CUTOFF")
    return commit, run, cutoff


def recent_rows(page):
    rows = page["workflow_runs"]
    require(type(rows) is list and type(page["total_count"]) is int and page["total_count"] >= 0
            and len(rows) == min(100, page["total_count"]) and len({r["id"] for r in rows}) == len(rows)
            and len({r["run_number"] for r in rows}) == len(rows), "INCOMPLETE_RUN_HISTORY")
    return rows


def standing_slot(policy, env, now, current, history, root):
    fields = {"approved", "schema", "kind", "code_sha256", "budgets", "acquire_only", "first_day",
              "reviewed_source", "predecessor_commit", "predecessor_source", "predecessor_run_id", "runtime_signature"}
    transition = policy.get("prior_standing")
    if "prior_standing" in policy:
        fields.add("prior_standing")
        require(isinstance(transition, dict) and set(transition) == {
            "generation", "reviewed_source", "policy_sha256", "accounted_504"}
            and all(isinstance(transition[k], str) and re.fullmatch("[0-9a-f]{40}", transition[k])
                    for k in ("generation", "reviewed_source"))
            and isinstance(transition["policy_sha256"], str) and re.fullmatch("[0-9a-f]{64}", transition["policy_sha256"])
            and isinstance(transition["accounted_504"], dict) and set(transition["accounted_504"]) == {
                "run_id", "job_id", "source", "day", "artifact_id", "artifact_digest"}, "INVALID_STANDING_TRANSITION")
    require(set(policy) == fields and policy["kind"] == "standing" and policy["acquire_only"] is False
            and env.get("SCAN_ACQUIRE_ONLY") == "false" and env.get("SCAN_SCHEDULE") in TRIGGERS
            and env["GITHUB_EVENT_NAME"] == "schedule" and current["head_repository"]["id"] == REPOSITORY_ID
            and current["path"] == WORKFLOW and current["status"] == "in_progress" and current["conclusion"] is None,
            "WRONG_STANDING_MODE")
    require(all(re.fullmatch("[0-9a-f]{40}", policy[k]) for k in ("reviewed_source", "predecessor_source", "predecessor_commit"))
            and re.fullmatch("[0-9a-f]{64}", policy["runtime_signature"])
            and type(policy["predecessor_run_id"]) is int and policy["predecessor_run_id"] > 0, "UNBOUND_STANDING_SOURCE")
    day = operating_day(current)
    release = dt.datetime.combine(day, dt.time(22), PACIFIC)
    end = release - dt.timedelta(minutes=45)
    require(date_value(policy["first_day"]) <= day == now.astimezone(PACIFIC).date()
            and stamp(current["created_at"]) <= now < end, "DAILY_WINDOW_CLOSED")
    cutoff = supported_cutoff(day)
    digest = hashlib.sha256(env["SCAN_DAILY_PILOT_JSON"].encode()).hexdigest()
    active_authority(env, digest)
    source = current["head_sha"]
    main_sha = live_main(root)
    ancestor(root, policy["reviewed_source"], source)
    ancestor(root, source, main_sha)
    require(closure_matches(root, source, main_sha) and closure_matches(root, source, policy["reviewed_source"]),
            "STANDING_SOURCE_CHANGED")
    commit, anchor, delivered = generation_anchor(root, main_sha, policy, digest, history)
    following = sorted((r for r in history if r["run_number"] > anchor["run_number"]), key=lambda r: r["run_number"])
    require(following and following[-1]["id"] == current["id"] and run_binding(following[-1]) == run_binding(current)
            and len(following) == current["run_number"] - anchor["run_number"]
            and all(r["run_number"] == anchor["run_number"] + i for i, r in enumerate(following, 1)),
            "INCOMPLETE_OR_SUPERSEDED_SUCCESSION")
    prior_term = transition if transition and commit == transition["generation"] else None
    spent_days = set()
    for prior in following[:-1]:
        spent = verify_standing_history(root, prior, policy["reviewed_source"], policy["predecessor_source"], prior_term)
        if spent is not None:
            require(delivered < supported_cutoff(spent) and spent < day and spent not in spent_days,
                    "BUDGET_DAY_SPENT")
            spent_days.add(spent)
    require(delivered <= cutoff, "PUBLICATION_AHEAD_OF_SLOT")
    receipt = dict(status="ALREADY_DELIVERED" if delivered == cutoff else "ADMITTED", kind="standing",
                   predecessor_commit=commit, policy_sha256=digest, source_cutoff_date=cutoff.isoformat(),
                   not_after_utc=end.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   release_not_after_utc=release.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), budgets=BUDGETS)
    if delivered < cutoff:
        shared_provider_available(root)
    return receipt


def admit(policy, env, now, pins, current, history, *, root=None, manual=None, predecessor=None):
    """Inputs are acquired fresh by main; tests exercise this exact decision."""
    require(env.get("GITHUB_ACTIONS") == "true" and env.get("GITHUB_REPOSITORY") == REPOSITORY,
            "WRONG_REPOSITORY")
    require(env.get("GITHUB_REF") == "refs/heads/main" and env.get("GITHUB_REF_TYPE") == "branch", "WRONG_REF")
    require(env.get("GITHUB_RUN_ATTEMPT") == "1" and current.get("run_attempt") == 1, "ATTEMPT_SPENT")
    require(env.get("GITHUB_WORKFLOW_REF") == REPOSITORY + "/" + WORKFLOW + "@refs/heads/main", "WRONG_WORKFLOW")
    require(current.get("workflow_id") == WORKFLOW_ID and current.get("repository", {}).get("id") == REPOSITORY_ID,
            "WRONG_RUN_REPOSITORY")
    require(str(current.get("id")) == env.get("GITHUB_RUN_ID") and
            str(current.get("run_number")) == env.get("GITHUB_RUN_NUMBER"), "WRONG_RUN")
    require(current.get("head_sha") == env.get("GITHUB_SHA") and current.get("head_branch") == "main" and
            current.get("event") == env.get("GITHUB_EVENT_NAME"), "WRONG_SOURCE_EVENT")
    require(policy.get("approved") is True and policy.get("schema") in ("scan-c13r-finite-1", RENEWABLE, STANDING), "NO_FINITE_POLICY")
    require(policy.get("code_sha256") == pins and set(pins) == set(CODE_PATHS), "CODE_CHANGED")
    require(policy.get("budgets") == BUDGETS and all(type(x) is int for x in policy['budgets'].values()), "WRONG_BUDGETS")
    require(env.get("SCAN_PROVIDER_HOLD") == "false", "PROVIDER_HOLD_OR_UNKNOWN")
    require(type(history) is list and len(history) <= 100, "INCOMPLETE_RUN_HISTORY")
    event = env["GITHUB_EVENT_NAME"]
    require(sum(x.get('id') == current['id'] for x in history) == 1, "CURRENT_RUN_MISSING_OR_DUPLICATE")
    require(all(x.get('workflow_id') == WORKFLOW_ID for x in history), "WRONG_HISTORY_WORKFLOW")
    if policy["schema"] == STANDING:
        return standing_slot(policy, env, now, current, history, root)
    common = {'approved','schema','kind','code_sha256','budgets','acquire_only'}
    extra = {'source_sha','run_number','not_before_utc','not_after_utc','release_not_after_utc','source_cutoff_date'} if event == 'workflow_dispatch' else {'dates','expires_utc','manual_run_id','manual_source_sha','runtime_signature'}
    renewable = policy["schema"] == RENEWABLE
    if renewable and event == "workflow_dispatch":
        extra.add("predecessor_run_id")
        if "manual_recovery" in policy:
            extra.add("manual_recovery")
        if "source_pr" in policy:
            extra = (extra - {"source_sha"}) | {"source_pr","reviewed_head_sha"}
    if renewable and event == "schedule":
        extra |= {"predecessor_run_id", "window_minutes"}
    require(set(policy) == common | extra and policy['acquire_only'] is False, "UNDECLARED_POLICY_OR_MODE")
    today = now.astimezone(ZoneInfo("America/Los_Angeles")).date()
    if renewable:
        cutoff, end, release = renewable_slot(policy, env, now, current, history, root=root, manual=manual, predecessor=predecessor)
    elif event == "workflow_dispatch":
        require(policy.get("kind") == "manual" and policy.get("source_sha") == env["GITHUB_SHA"], "WRONG_MANUAL_SOURCE")
        require(type(policy.get("run_number")) is int and policy["run_number"] == current["run_number"], "WRONG_MANUAL_RUN")
        start, end, release = (stamp(policy[k]) for k in ("not_before_utc", "not_after_utc", "release_not_after_utc"))
        require(start <= now < end <= release <= MANUAL_EXPIRY and release-start <= dt.timedelta(hours=4), "MANUAL_WINDOW_CLOSED")
        cutoff = policy.get("source_cutoff_date")
        require(cutoff == (today-dt.timedelta(days=1)).isoformat() == env.get("SCAN_SOURCE_CUTOFF_DATE"), "WRONG_CUTOFF")
        require(not any(x["id"] != current["id"] and stamp(x["created_at"]) >= start for x in history), "COMPETING_CAMPAIGN")
    elif event == "schedule":
        require(policy.get("kind") == "pilot" and policy.get("dates") == [d.isoformat() for d in PILOT_DATES], "NO_PILOT")
        require(policy.get("expires_utc") == "2026-11-20T08:00:00Z" and now < EXPIRY, "INACTIVE_EXPIRED")
        day = stamp(current["created_at"]).date()
        require(day in PILOT_DATES and day == now.date(), "INACTIVE_OUTSIDE_PILOT_DATE")
        start = dt.datetime.combine(day, dt.time(14, 30), dt.timezone.utc)
        end = dt.datetime.combine(day, dt.time(17), dt.timezone.utc)
        release = end + dt.timedelta(minutes=15)
        require(start <= now < end and release < EXPIRY, "PILOT_DAILY_WINDOW_CLOSED")
        manual = [x for x in history if x["id"] == policy.get("manual_run_id")]
        require(len(manual) == 1 and manual[0]["event"] == "workflow_dispatch" and
                manual[0]["run_attempt"] == 1 and manual[0]["status"] == "completed" and
                manual[0]["conclusion"] == "success" and manual[0]["head_sha"] == policy.get("manual_source_sha"), "MANUAL_HEALTH_UNPROVED")
        runs = [x for x in history if stamp(x["created_at"]).date() in PILOT_DATES]
        require(len(runs) <= 7 and all(x["event"] == "schedule" and x["run_attempt"] == 1 for x in runs), "PILOT_DUPLICATE_OR_MANUAL")
        days = [stamp(x["created_at"]).date() for x in runs]
        require(len(set(days)) == len(days) and sum(x["id"] == current["id"] for x in runs) == 1, "PILOT_DATE_SPENT")
        prior = [x for x in runs if x["id"] != current["id"]]
        require(all(x["status"] == "completed" and x["conclusion"] == "success" for x in prior), "PRIOR_CAMPAIGN_FAILED_OR_UNKNOWN")
        require(set(d for d in PILOT_DATES if d < day) == set(stamp(x["created_at"]).date() for x in prior), "PRIOR_SCHEDULE_MISSING")
        require(isinstance(policy.get("runtime_signature"), str) and re.fullmatch(r"[0-9a-f]{64}", policy["runtime_signature"]), "RUNTIME_UNBOUND")
        cutoff = (today-dt.timedelta(days=1)).isoformat()
    else:
        raise Refused("WRONG_EVENT")
    require((renewable or (today.year == 2026 and today.month == 11)) and policy.get("acquire_only", False) is False and
            env.get("SCAN_ACQUIRE_ONLY", "false") == "false", "WRONG_MODE_OR_YEAR")
    require(now + dt.timedelta(seconds=BUDGETS["SCAN_HTTP_CAMPAIGN_SECONDS"]+30) < end and
            now + dt.timedelta(seconds=1200+900+1800) < release, "INSUFFICIENT_REMAINING_WINDOW")
    return {"status":"ADMITTED", "kind":policy["kind"], "source_cutoff_date":cutoff,
            "not_after_utc":end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "release_not_after_utc":release.strftime("%Y-%m-%dT%H:%M:%SZ"), "budgets":BUDGETS}

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fp.close()
        raise Refused("GITHUB_REDIRECT")

def infrastructure_status(stage, error):
    """Use fixed categories only. Exception messages may contain untrusted bytes."""
    if isinstance(error, urllib.error.HTTPError):
        kind = f"HTTP_{error.code}" if type(error.code) is int and 100 <= error.code <= 599 else "HTTP_ERROR"
    elif isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        kind = "TIMEOUT"
    elif isinstance(error, urllib.error.URLError):
        kind = "TRANSPORT"
    elif isinstance(error, (UnicodeError, json.JSONDecodeError)):
        kind = "INVALID_ENCODING_OR_JSON"
    elif isinstance(error, (KeyError, IndexError, TypeError, ValueError)):
        kind = "INVALID_STRUCTURE"
    elif isinstance(error, subprocess.CalledProcessError):
        kind = "COMMAND_FAILED"
    elif isinstance(error, OSError):
        kind = "IO_ERROR"
    else:
        kind = "UNEXPECTED_ERROR"
    return f"{stage}_{kind}"


def github(path):
    require(valid_history_endpoint(path, standing=os.environ.get("SCAN_NRCS_CLEARANCE", "").startswith("schedule/standing/")), "INVALID_HISTORY_ENDPOINT")
    token = os.environ.get("GH_TOKEN", "")
    require(bool(token), "MISSING_JOB_READ_TOKEN")
    headers = {"Accept":"application/vnd.github+json", "X-GitHub-Api-Version":"2022-11-28"}
    # This public PR is readable over GitHub HTTPS with no PR permission on the job token.
    # Run and job history always use the job's authenticated Actions read permission.
    if not path.startswith("pulls/"):
        headers["Authorization"] = "Bearer "+token
    request = urllib.request.Request("https://api.github.com/repos/"+REPOSITORY+"/"+path, headers=headers)
    if path.startswith("pulls/"):
        stage = "GITHUB_REVIEWED_PR"
    elif path in (RUN167_ARTIFACTS, RUN170_ARTIFACTS):
        stage = "GITHUB_PRIOR_CONTROL"
    elif "/jobs?" in path:
        stage = "GITHUB_PRIOR_JOBS"
    elif path.startswith("actions/workflows/"):
        stage = "GITHUB_RUN_HISTORY"
    else:
        stage = "GITHUB_RUN_DETAIL"
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as response:
            body=response.read(4*1024**2+1)
            require(response.status == 200 and len(body) <= 4*1024**2, "HISTORY_RESPONSE_LIMIT")
        return json.loads(body)
    except Refused:
        raise
    except Exception as error:
        raise Refused(infrastructure_status(stage, error)) from None

def valid_history_endpoint(path, *, standing=False):
    if standing:
        if path in (WORKFLOW_STATE, RECENT) or re.fullmatch(r"actions/runs/[1-9][0-9]*/artifacts\?per_page=100", path):
            return True
        if any(path == f"actions/workflows/{workflow}/runs?per_page=100&status={state}"
               for workflow in PEERS for state in ACTIVE_STATES):
            return True
    if re.fullmatch(r"pulls/[1-9][0-9]*", path):
        return True
    if re.fullmatch(r"actions/runs/[1-9][0-9]*(?:/jobs\?filter=all&per_page=100)?", path) or path in (LEGACY_HISTORY, RUN167_ARTIFACTS, RUN170_ARTIFACTS):
        return True
    match = re.fullmatch(rf"actions/workflows/{WORKFLOW_ID}/runs\?created=([0-9-]+)\.\.([0-9-]+)&per_page=100", path)
    if not match:
        return False
    try:
        return 0 <= (date_value(match[2])-date_value(match[1])).days <= 8
    except Refused:
        return False


def durable(path, value):
    with path.open("x") as f:
        json.dump(value, f, sort_keys=True);f.write("\n");f.flush();os.fsync(f.fileno())

def main():
    parser=argparse.ArgumentParser();parser.add_argument("phase", choices=["initial", "pre-acquisition", "publication"])
    phase=parser.parse_args().phase
    try:
        control=Path(os.environ["RUNNER_TEMP"])/"scan-control"
        control.mkdir(exist_ok=True)
    except Exception as error:
        raise SystemExit(infrastructure_status("RECEIPT_DIRECTORY", error)) from None
    receipt={"status":"REFUSED", "provider_invoked_by_guard":False, "source_sha":os.environ.get("GITHUB_SHA"),
             "run_id":os.environ.get("GITHUB_RUN_ID"), "run_attempt":os.environ.get("GITHUB_RUN_ATTEMPT")}
    stage = "POLICY"
    try:
        root=Path.cwd().resolve();now=dt.datetime.now(dt.timezone.utc)
        event=os.environ.get("GITHUB_EVENT_NAME")
        raw=os.environ.get("SCAN_DAILY_PILOT_JSON" if event == "schedule" else "SCAN_LIVE_APPROVAL_JSON", "")
        require(0 < len(raw.encode()) <= 16384, "NO_FINITE_POLICY")
        policy=json.loads(raw)
        standing = policy.get("schema") == STANDING
        if phase == "publication":
            require(standing and event == "schedule", "WRONG_PUBLICATION_MODE")
            digest = hashlib.sha256(raw.encode()).hexdigest()
            require(digest == os.environ["SCAN_ADMITTED_DIGEST"], "STANDING_POLICY_CHANGED")
            active_authority(os.environ, digest)
            prior = os.environ["SCAN_ADMITTED_PREDECESSOR"]
            require(re.fullmatch("[0-9a-f]{40}", prior) and re.fullmatch("[1-9][0-9]*", os.environ["GITHUB_RUN_ID"])
                    and os.environ["GITHUB_RUN_ATTEMPT"] == "1", "UNBOUND_PUBLICATION")
            main_sha = live_main(root)
            require(latest_generation(root, main_sha) == prior and
                    closure_matches(root, os.environ["GITHUB_SHA"], main_sha), "PREDECESSOR_OR_SOURCE_CHANGED")
            from scan_soil_moisture_publisher import SUMMARY_PATH, TRACE_SUMMARY_PATH
            candidate_root = Path(os.environ["RUNNER_TEMP"]) / "scan-soil-moisture-candidate"
            cutoff = date_value(os.environ["SCAN_ADMITTED_CUTOFF"])
            for path in (SUMMARY_PATH, TRACE_SUMMARY_PATH):
                summary = json.loads((candidate_root / "candidate" / path).read_text())
                require(summary["source_cutoff_date"] == cutoff.isoformat(), "WRONG_CANDIDATE_CUTOFF")
            metadata = json.loads((candidate_root / "candidate-metadata.json").read_text())
            bundle = bundle_digest({entry["path"]: entry["sha256"] for entry in metadata["files"]})
            print(f"{SUBJECT} (run {os.environ['GITHUB_RUN_ID']}/1) {digest} {prior} {bundle}")
            receipt["status"] = "PUBLICATION_VERIFIED"
            return
        # Only a standing policy can authorize the backup event.
        if event == "schedule" and not standing:
            require(os.environ.get("SCAN_SCHEDULE", TRIGGERS[0]) == TRIGGERS[0], "BACKUP_REQUIRES_STANDING")
        # Expired/inactive schedules refuse without a history or provider call.
        history_url = LEGACY_HISTORY
        renewable = policy.get("schema") == RENEWABLE
        if standing:
            require(event == "schedule" and os.environ.get("SCAN_NRCS_CLEARANCE") ==
                    "schedule/standing/" + hashlib.sha256(raw.encode()).hexdigest(), "STANDING_CLEARANCE_OR_HOLD")
            history_url = RECENT
        elif renewable:
            days, start, release = calendar(policy,event)
            require(start <= now < release, "INACTIVE_WINDOW_OR_RUN")
            history_url = history_path(days, recovery="manual_recovery" in policy)
        elif event == "schedule":
            require(now < EXPIRY, "INACTIVE_EXPIRED")
            require(now.date() in PILOT_DATES, "INACTIVE_OUTSIDE_PILOT_DATE")
        stage = "CHECKOUT"
        head=subprocess.check_output(["git", "rev-parse", "HEAD"], timeout=5, text=True).strip()
        require(head == os.environ.get("GITHUB_SHA"), "CHECKOUT_MISMATCH")
        current=github("actions/runs/"+os.environ["GITHUB_RUN_ID"])
        stage = "RUN_HISTORY"
        page = github(history_url)
        history = recent_rows(page) if standing else complete_history(page, "workflow_runs")
        manual = predecessor = None
        if renewable and event == "workflow_dispatch":
            if not any(r["id"] == policy["predecessor_run_id"] for r in history):
                predecessor = github(f"actions/runs/{policy['predecessor_run_id']}")
        if renewable and event == "schedule":
            manual = github(f"actions/runs/{policy['manual_run_id']}")
            stage = "DAILY_SOURCES"
            check_daily_sources(root, head, policy, manual, history)
        now=dt.datetime.now(dt.timezone.utc)  # Do not reuse a pre-network clock.
        stage = "SOURCE_PINS"
        pins = code_pins(root)
        stage = "ADMISSION_DECISION"
        receipt.update(admit(policy, dict(os.environ), now, pins, current, history, root=root, manual=manual, predecessor=predecessor))
        now=dt.datetime.now(dt.timezone.utc)  # Recheck fit after any prior-job evidence read.
        if standing and receipt["status"] == "ALREADY_DELIVERED":
            require(phase == "initial", "PREDECESSOR_CHANGED_DURING_PREPARATION")
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write("no_work=true\n")
            return
        if standing and phase == "pre-acquisition":
            first = json.loads((control / "approval-initial.json").read_text())
            require(first["status"] == "ADMITTED" and first["predecessor_commit"] == receipt["predecessor_commit"]
                    and first["policy_sha256"] == receipt["policy_sha256"]
                    and first["source_cutoff_date"] == receipt["source_cutoff_date"], "STANDING_BINDING_CHANGED")
        if renewable or standing:
            require(now + dt.timedelta(seconds=BUDGETS["SCAN_HTTP_CAMPAIGN_SECONDS"]+30) < stamp(receipt["not_after_utc"]) and
                    now + dt.timedelta(seconds=1200+900+1800) < stamp(receipt["release_not_after_utc"]),
                    "INSUFFICIENT_REMAINING_WINDOW")
        # Setup/provision/qualification 60 min + acquisition 20 + publisher 15 + queue/Pages/
        # closure reserve 30. This is configured fit, not a runtime prediction.
        if phase == 'initial':
            require(now + dt.timedelta(seconds=3600+1200+900+1800) < stamp(receipt['release_not_after_utc']), 'INSUFFICIENT_COMPLETE_RUN_FIT')
        stage = "DISK_HEADROOM"
        require(shutil.disk_usage(root).free >= 12*1024**3, "INSUFFICIENT_HOST_HEADROOM")
        if phase == 'initial':
            stage = "MEMORY_HEADROOM"
            mem=dict(line.split(':',1) for line in Path('/proc/meminfo').read_text().splitlines())
            require(int(mem['MemAvailable'].split()[0])*1024 > 5*1024**3, 'INSUFFICIENT_MEMORY_HEADROOM')
        if phase == "pre-acquisition":
            stage = "QUALIFICATION"
            qualification=json.loads((control/"hosted-qualification.json").read_text())
            require(qualification.get("status") == "PASS" and qualification.get("platform") == "linux" and
                    qualification.get("source_sha") == head, "HOSTED_QUALIFICATION_MISSING")
            stage = "RUNTIME_LOCK"
            runtime=json.loads((control/"runtime-lock.json").read_text());signature=runtime_signature(runtime)
            require(policy["kind"] == "manual" or signature == policy["runtime_signature"], "RUNTIME_CHANGED")
            receipt["runtime_signature"]=signature
            if standing:
                active_authority(os.environ, receipt["policy_sha256"])
                now = dt.datetime.now(dt.timezone.utc)
                require(now + dt.timedelta(seconds=BUDGETS["SCAN_HTTP_CAMPAIGN_SECONDS"] + 30) < stamp(receipt["not_after_utc"])
                        and now + dt.timedelta(minutes=65) < stamp(receipt["release_not_after_utc"]),
                        "INSUFFICIENT_REMAINING_WINDOW")
            stage = "RESERVATION"
            cutoff_date = receipt["source_cutoff_date"]
            durable(control/"campaign-reservation.json", {"state":"UNKNOWN_RESERVED_BEFORE_LAUNCH", "run_id":current["id"],
                "source_cutoff_date":cutoff_date, "request_plan":request_plan(root, cutoff_date),
                "attempt":1, "maximum_requests":87, "maximum_decoded_bytes":182452224})
        receipt["policy_sha256"]=hashlib.sha256(raw.encode()).hexdigest()
        stage = "RUNNER_OUTPUTS"
        with open(os.environ["GITHUB_ENV"], "a") as f:
            for k,v in BUDGETS.items():f.write(k+"="+str(v)+"\n")
            f.write("SCAN_SOURCE_CUTOFF_DATE="+receipt["source_cutoff_date"]+"\n")
            f.write("SCAN_RUN_DEADLINE_UTC="+receipt["not_after_utc"]+"\n")
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write("release_not_after="+receipt["release_not_after_utc"]+"\n")
            f.write("publication_mode=" + ("standing" if standing else "finite") + "\n")
            if standing:
                f.write("policy_digest="+receipt["policy_sha256"]+"\n")
                f.write("predecessor_commit="+receipt["predecessor_commit"]+"\n")
                f.write("cutoff="+receipt["source_cutoff_date"]+"\n")
    except Refused as e:
        receipt["status"]=str(e);raise SystemExit("SCAN admission: "+str(e))
    except Exception as error:
        receipt["status"] = infrastructure_status(stage, error)
        raise SystemExit("SCAN admission: " + receipt["status"]) from None
    finally:
        try:
            durable(control/("approval-"+phase+".json"), receipt)
        except Exception as error:
            raise SystemExit(infrastructure_status("ADMISSION_RECEIPT", error)) from None
    print("SCAN "+phase+" admission passed.")

if __name__ == "__main__":main()
