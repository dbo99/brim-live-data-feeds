"""One read-only historical evidence comparison on the isolated diagnostic ref."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import cdec_live_jobs as jobs
from cdec_backoff import CLEAR, check
from cdec_control_entry import recovery_category, vetted_reason
from cdec_record import GitRecord, LiveAPI
from cdec_session import spend_totals

BASE = "8faaec232682d3f819f948a421896d1ad1e5d550"
BRANCH = "codex/cdec-read-diagnostic-20261210"
WORKFLOW = ".github/workflows/qualify-cdec-live-offline.yml"
DISPATCHER = 13547204
CHILD = "f20834470f5329a6fc615fd230840b43ceeda7ef"
PARENT = "70be17e78ea472834874c58ba9f814dfa3169ebf"
TICKET = "fc8f6f93ee264a3c3d2671701ebd9e0b52172747"
LOG38 = "93f9e87ee923d421f11664627e4f4a477aa67b5adc84c79fe808e67f8d53a9c6"
LOG36 = "c658653b1a4476676b814d0f710ccb8e63247d3f6b7d3619fdea3769793ea9e7"
RECEIPT = "52c655e1980639bc87b3bbe720c192226b6b17acd7ac580359427a59be8c5230"


def verify_run(api, run_id, number, workflow_id, path, branch, sha, status):
    run = api("GET", f"actions/runs/{run_id}/attempts/1")
    check(run["repository"]["id"] == run["head_repository"]["id"] == jobs.REPO_ID
          and run["actor"]["id"] == run["triggering_actor"]["id"] == DISPATCHER
          and run["event"] == "workflow_dispatch" and run["run_attempt"] == 1
          and run["head_sha"] == sha and run["head_branch"] == branch and run["path"] == path
          and run["workflow_id"] == workflow_id and run["id"] == run_id
          and run["run_number"] == number and run["status"] == status, "Run identity")
    return run


def historical_fields(api):
    run = verify_run(api, 48627307739, 38, jobs.RECOVERY_ID, jobs.RECOVERY_WORKFLOW,
                     "main", BASE, "completed")
    page = api("GET", "actions/runs/48627307739/attempts/1/jobs?per_page=100")
    job, = page["jobs"]
    check(page["total_count"] == 1 and job["id"] == 149441445724 and job["name"] == "control"
          and job["run_id"] == run["id"] and job["run_attempt"] == 1 and job["head_sha"] == BASE
          and job["status"] == "completed" and job["conclusion"] == run["conclusion"] == "failure",
          "Closed diagnostic predecessor")
    raw = jobs.recovery_step("original-log-download", jobs.recovery_job_log, job["id"])
    check(hashlib.sha256(raw).hexdigest() == LOG38 and len(raw) == 18035, "Historical bytes")
    decision, = re.findall(rb"(?m)^\S+Z   SWE_RECOVERY: (\S+)\r?$", raw)
    f = decision.decode("ascii").split("/")
    check(len(f) == 17 and f[:4] == ["complete-cdec", BASE, str(DISPATCHER), "38"]
          and f[5:8] == [PARENT, TICKET, "48482772634"] and f[10:12] == ["16369624976", RECEIPT]
          and f[13:] == [CHILD, "48492840222", "148967737525", LOG36], "Historical decision")
    print(f"stage=closed-log bytes={len(raw)} sha256={LOG38}", flush=True)
    return run, f


def fence(api):
    check(os.environ["FENCE_AT_DISPATCH"] == "true"
          and api("GET", "actions/workflows/288862661")["state"] == "disabled_manually"
          and api("GET", "actions/workflows/437830969")["state"] == "active", "Fence unavailable")


def diagnostic():
    step = jobs.recovery_step
    env = os.environ
    source = env["GITHUB_SHA"]
    checkout = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, timeout=5).strip()
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
    check(checkout == source == env["GITHUB_WORKFLOW_SHA"]
          and event["inputs"] == {"expected_source": source}
          and env["GITHUB_WORKFLOW_REF"] == f"{jobs.REPO}/{WORKFLOW}@refs/heads/{BRANCH}",
          "Diagnostic checkout")
    api = step("repository", LiveAPI, env["GH_TOKEN"], recovery_reader=True)
    step("ruleset", jobs.verify_rules, api, 28537211, "2026-12-01T19:49:23.218-08:00")
    step("dispatch-run", verify_run, api, int(env["GITHUB_RUN_ID"]), 8, 437830971,
         WORKFLOW, BRANCH, source, "in_progress")
    step("workflow-fence", fence, api)
    store = GitRecord(api)
    check(step("protected-tip", store.tip) == CHILD, "Protected tip")
    run, fields = step("original-job", historical_fields, api)
    historical = step("original-decision", jobs.interrupted_decision, store, fields, run)
    print(f"stage=original-log bytes=18043 sha256={LOG36}", flush=True)
    owner = dict(feed="swe", attempt=1, run=int(fields[7]), job=int(fields[8]), source=fields[9])
    rec, (aid, graph, rows) = step("spending-evidence", jobs.failure_evidence, api,
                                   {"GITHUB_SHA": historical}, owner, TICKET)
    check(aid == 16369624976 and rec["spent_sha256"] == RECEIPT and graph == fields[12]
          and spend_totals(rows) == ({"NRCS": 11, "CDEC": 16}, 1052802, 5247106)
          and [r for r in rows if r[0] == "CDEC"][15][4:] == ["unknown", False], "Spending mismatch")
    print(f"stage=receipt bytes=1266 sha256={RECEIPT}", flush=True)
    _, owned = step("ownership", store.read_commit, TICKET)
    commit, accounting = step("accounting-parent", store.read_commit, PARENT)
    check(owned == dict(scope=CLEAR["scope"], state="owned", owner=owner)
          and accounting == rec and [p["sha"] for p in commit["parents"]] == [TICKET], "History mismatch")
    step("final-fence", fence, api)
    step("final-readback", jobs.confirm_completion_tip, store, CHILD)
    # Redirect the output helper to a disposable file. The real job receives no output.
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "probe"
        os.environ["GITHUB_OUTPUT"] = str(path)
        step("attestation-output", jobs.output, "diagnostic", "readback")
        check(path.read_bytes() == b"diagnostic=readback\n", "Disposable output")
    print("stage=end-of-reads category=pass", flush=True)


if __name__ == "__main__":
    try:
        jobs.recovery_step("completion-entry", diagnostic)
    except Exception as exc:
        stage = getattr(exc, "_cdec_recovery_stage", "completion-entry")
        category = recovery_category(exc)
        reason = vetted_reason(exc) or ""
        match = re.fullmatch(r"Control API HTTP ([1-5][0-9]{2})", reason)
        code = int(match[1]) if match else getattr(exc, "_cdec_cli_status", None)
        suffix = f" http={code}" if type(code) is int and 100 <= code <= 599 else ""
        sys.exit(f"stage={stage} category={category}{suffix}")
