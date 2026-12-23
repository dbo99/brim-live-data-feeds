"""Branch-only read qualification. No production tip, demand upload or Git writer."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import io
import json
import os
import re
import sys
import time

sys.path.insert(0, str(Path.cwd() / "scripts"))
import cdec_live as live
import cdec_live_jobs as jobs
import cdec_record as record

HISTORICAL = "ce76278bb62102b687e151c074b6353043ee0dce"
LOG = "852673c369aa460849f033508e85a13222757273bfe5cf10afb0768162a589cb"
RECEIPT = "ec34b15ea91399438a58ffba5be19d446cce240314b8cc2dbab376f71a3855f1"
metrics = {}
clock = time.monotonic


class HistoricalView:
    """Only the immutable decoder is shared. Neither GitRecord.tip nor replace is exposed."""
    read_commit = record.GitRecord.read_commit

    def read(self):
        return HISTORICAL, self.read_commit(HISTORICAL)[1]

    def __init__(self, fetch):
        self.api = jobs.receive_reads(fetch)

    def tip(self):
        return HISTORICAL

    def replace(self, expected, state, *, before_claim):
        assert expected == HISTORICAL and state == dict(live.CLEAR, state="owned", owner=owner)
        start = clock()
        live.public_state(state)
        live.verify_rules(self.api, 28537211, "2026-12-01T19:49:23.218-08:00")
        before_claim()
        metrics["recheck_s"] = clock() - start
        return "simulation-only"


def sample(role):
    global owner
    assert role in ("control", "collector")
    src = os.environ["GITHUB_SHA"]
    run_id = int(os.environ["GITHUB_RUN_ID"])
    here = f"actions/runs/{run_id}/attempts/1"
    # The real job token must read this run's current metadata on every
    # mutable successor lookup. Only the future SWE job and marker are fixtures.
    begin = clock()
    client = record.LiveAPI(os.environ["GH_TOKEN"], recovery_reader=True)
    actual = client("GET", here)
    assert actual["workflow_id"] == 437830971 and actual["event"] == "workflow_dispatch"
    assert actual["head_sha"] == src and actual["run_attempt"] == 1
    owner = dict(feed="swe", run=99999001, attempt=1, job=99999002, source=src)
    future = f"actions/runs/{owner['run']}"
    base = "slots-v1/2026-12-23/" + src + "/" + "b"*40 + "/after-99999000"
    rule = "swe-recv-next-day-v1/" + sha256(base.encode()).hexdigest() + "/standing"
    env = dict(GITHUB_SHA=src, CDEC_RULESET_ID="28537211",
               CDEC_RULESET_VERSION="2026-12-01T19:49:23.218-08:00",
               SWE_CLEARANCE=base, CDEC_RECEIVE_RULE=rule,
               SHARED_PROVIDER_HOLD="false", CDEC_ROOT="0"*40)
    parent = dict(GITHUB_SHA=src, GITHUB_WORKFLOW_SHA=src, CDEC_WORKFLOW="swe",
                  GITHUB_REPOSITORY=jobs.REPO, GITHUB_REPOSITORY_ID=str(jobs.REPO_ID),
                  GITHUB_REF="refs/heads/main", GITHUB_REF_TYPE="branch",
                  GITHUB_WORKFLOW_REF=jobs.REPO + "/" + jobs.PATHS["swe"] + "@refs/heads/main",
                  GITHUB_RUN_ID=str(owner["run"]), GITHUB_RUN_ATTEMPT="1",
                  GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="schedule")
    synthetic = "2026-12-24T15:"
    # Advance the simulated event clock by real elapsed time, including HTTP.
    def now():
        return jobs.utc(synthetic + "12:43Z") + (clock() - begin)

    run = dict(repository={"id": jobs.REPO_ID}, head_repository={"id": jobs.REPO_ID},
               id=owner["run"], head_sha=src, head_branch="main", event="schedule",
               path=jobs.PATHS["swe"], workflow_id=jobs.WORKFLOW_IDS["swe"], run_attempt=1,
               run_number=99999, status="in_progress", created_at=synthetic + "07:43Z")
    steps = [dict(name=n, conclusion="success", status="completed") for n in jobs.SWE_BEFORE_BUILD]
    steps.append(dict(name=jobs.BUILD["swe"], started_at=synthetic + "10:43Z", status="in_progress"))
    prep = dict(id=owner["job"], name="prepare-candidate", steps=steps, head_sha=src,
                run_id=owner["run"], run_attempt=1, started_at=synthetic + "08:00Z", status="in_progress")
    name = jobs.marker(owner, HISTORICAL, rule)
    marker = dict(name=name, expired=False, size_in_bytes=6, digest="sha256:" + jobs.READY_DIGEST,
                  created_at=synthetic + "12:43Z",
                  workflow_run=dict(id=owner["run"], repository_id=jobs.REPO_ID, head_repository_id=jobs.REPO_ID,
                                    head_branch="main", head_sha=src))
    metrics.update(reads=2, mutable=0, logs=0)
    def fetch(method, path):
        assert method == "GET" and not path.startswith("git/ref")
        metrics["reads"] += 1
        metrics["stage"] = "get-" + path.split("/")[0]
        if not path.startswith(future + "/"):
            return client("GET", path)
        metrics["mutable"] += 1
        if path == future + "/attempts/1":
            r = client("GET", here)
            assert r["head_sha"] == src and r["run_attempt"] == 1
            # A sibling awaiting its runner can keep the QA aggregate queued.
            # Require a fresh, matching in-progress role even in that case.
            if r["status"] == "queued":
                page = client("GET", here + "/jobs?per_page=100")
                metrics["reads"] += 1
                assert page["total_count"] == len(page["jobs"])
                active, = [j for j in page["jobs"] if j["name"] == role]
                assert active["status"] == "in_progress" and active["run_attempt"] == 1
                assert active["head_sha"] == src and active["run_id"] == run_id
            else:
                assert r["status"] == "in_progress"
            return run
        if path == future + "/attempts/1/jobs?per_page=100":
            page = client("GET", here + "/jobs?per_page=100")
            assert len(page["jobs"]) == page["total_count"]
            job, = [j for j in page["jobs"] if j["name"] == role]
            assert job["head_sha"] == src and job["status"] == "in_progress" and job["run_attempt"] == 1
            return dict(total_count=1, jobs=[prep])
        assert path == future + "/artifacts?per_page=100&name=" + name
        page = client("GET", path.replace(future, f"actions/runs/{run_id}", 1))
        assert page["total_count"] == 0 and page["artifacts"] == []
        return dict(total_count=1, artifacts=[marker])

    download = jobs.recovery_job_log
    def timed(job):
        assert metrics["logs"] == 0 and job == 157761558423
        metrics["stage"] = "job-log"
        start = clock()
        raw = download(job)
        metrics.update(log_s=clock() - start, logs=1, log_hash=sha256(raw).hexdigest())
        assert metrics["log_hash"] == LOG
        return raw

    view = HistoricalView(fetch)
    with patch.object(jobs, "recovery_job_log", timed), patch.object(jobs, "time", SimpleNamespace(time=now)):
        if role == "collector":
            holder = live.CollectorRecord(view, owner, None, None, None)
            assert jobs.swe_cdec_activity(view, env, int(now()), holder) == "allowed"
            assert holder.receive_parent == HISTORICAL and holder.receive_rule == rule
        else:
            live.verify_rules(view.api, int(env["CDEC_RULESET_ID"]), env["CDEC_RULESET_VERSION"])
            current = jobs.checked_attempt(view.api, parent, terminal=True)
            assert jobs.owner_for(parent, current) == owner
            assert jobs.demand(view.api, owner, HISTORICAL, current, now(), rule)
            assert jobs.checked_attempt(view.api, parent)["id"] == owner["job"]
            metrics["before_review_s"] = clock() - begin
            assert jobs.receive_claim(view, env, parent, owner, HISTORICAL, rule) == "simulation-only"
    elapsed = clock() - begin
    receipt = view.read()[1]["component"]["receipt"]
    metrics.update(elapsed_s=elapsed, receipt_hash=sha256(record.encode(receipt)).hexdigest())
    assert metrics["receipt_hash"] == RECEIPT and metrics["logs"] == 1 and metrics["mutable"] >= 2
    metrics["stage"] = "margin"
    if role == "control":
        assert metrics["recheck_s"] > 0 and elapsed + 15 < 60 and elapsed + 15 < 90
    metrics["stage"] = "pass"


if __name__ == "__main__":
    try:
        with redirect_stdout(io.StringIO()):
            sample(sys.argv[1])
    except Exception as error:
        metrics["error"] = type(error).__name__
        status = re.fullmatch(r"Control API HTTP (\d{3})", str(error))
        if status:
            metrics["http"] = int(status[1])
        print("Read check failed", json.dumps(metrics, sort_keys=True))
        sys.exit(1)
    print("Read check passed", json.dumps(metrics, sort_keys=True))
