"""Offline checks for the one-time SWE410 controller dispatch."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import cdec_live_jobs as jobs
from cdec_backoff import CLEAR, Hold
from cdec_record import LiveAPI


class ManualRecovery(unittest.TestCase):
    source = "a" * 40
    child = "b" * 40
    workflow = ".github/workflows/cdec-live-control.yml"

    def setUp(self):
        repo = {"id": jobs.REPO_ID}
        sender = {"id": 123}
        created = "2026-12-01T00:00:00Z"
        self.now = int(jobs.utc(created)) + 5
        self.deadline = self.now + 300
        self.run = dict(repository=repo, head_repository=repo, head_branch="main", head_sha=self.source,
                        path=self.workflow, workflow_id=437830969, id=321, actor=sender, triggering_actor=sender,
                        event="workflow_dispatch", run_attempt=1, status="in_progress", created_at=created)
        owner = jobs.SWE410_OWNER
        self.old = dict(repository=repo, head_repository=repo, head_branch="main", head_sha=owner["source"],
                        path=jobs.PATHS["swe"], workflow_id=jobs.WORKFLOW_IDS["swe"], id=owner["run"],
                        run_number=410, event="schedule", run_attempt=1, status="completed", conclusion="failure")
        rows = [dict(run_id=owner["run"], run_attempt=1, head_sha=owner["source"], status="completed",
                     id=job_id, name=name, conclusion=outcome, steps=[])
                for job_id, name, outcome in [(owner["job"], "prepare-candidate", "failure"),
                                               (1234, "publish-to-main", "skipped")]]
        self.page = dict(total_count=len(rows), jobs=rows)
        self.graph = patch.object(jobs, "SWE410_GRAPH", jobs.incident_graph(rows))
        self.graph.start()
        self.addCleanup(self.graph.stop)
        decision = f"manual-release-unknown/{self.source}/123/{self.deadline}/{jobs.SWE410_TICKET}"
        self.event = dict(repository=repo, sender=sender, inputs={"swe410_decision": decision})
        self.env = dict(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_JOB="control", GITHUB_ACTIONS="true",
                        CDEC_MODE="production", GITHUB_REF_TYPE="branch", GITHUB_REF="refs/heads/main",
                        GITHUB_REPOSITORY=jobs.REPO, GITHUB_REPOSITORY_ID=str(jobs.REPO_ID),
                        GITHUB_WORKFLOW_REF=f"{jobs.REPO}/{self.workflow}@refs/heads/main",
                        GITHUB_RUN_ATTEMPT="1", GITHUB_SHA=self.source, GITHUB_WORKFLOW_SHA=self.source,
                        GITHUB_RUN_ID="321", GITHUB_ACTOR_ID="123", SWE410_APPLY=decision,
                        SWE410_CLEARANCE_ABSENT="true", SHARED_PROVIDER_HOLD="false",
                        GH_TOKEN="fixture", CDEC_RULESET_ID="7", CDEC_RULESET_VERSION=created)
        self.swe = dict(id=jobs.WORKFLOW_IDS["swe"], path=jobs.PATHS["swe"], state="disabled_manually")
        self.parent = {"parents": [{"sha": "2d9c99263f736da83a27041b625b329e2451228b"}]}
        self.owned = dict(state="owned", scope=CLEAR["scope"], owner=owner.copy())
        self.revision = jobs.SWE410_TICKET
        self.before_patch = lambda: None
        self.writes = []
        self.store_reads = []
        self.workflow_reads = 0

    def api(self, method, path, body=None):
        if method == "GET":
            if path == "actions/workflows/288862661":
                self.workflow_reads += 1
                return self.swe
            return {"actions/runs/321/attempts/1": self.run,
                    "actions/runs/47474611402/attempts/1": self.old,
                    "actions/runs/47474611402/attempts/1/jobs?per_page=100": self.page,
                    "git/ref/heads/ops/cdec-backoff": dict(ref="refs/heads/ops/cdec-backoff",
                                                          object=dict(type="commit", sha=self.revision))}[path]
        if (method, path) == ("POST", "git/trees"):
            self.assertEqual(body["tree"], [dict(path="cdec-backoff.json", mode="100644", type="blob",
                                                content=jobs.encode(CLEAR).decode())])
            return {"sha": "c" * 40}
        if (method, path) == ("POST", "git/commits"):
            self.assertEqual(body["parents"], [jobs.SWE410_TICKET])
            self.before_patch()
            return dict(sha=self.child, tree={"sha": body["tree"]}, parents=[{"sha": jobs.SWE410_TICKET}])
        self.assertEqual((method, path, body), ("PATCH", "git/refs/heads/ops/cdec-backoff",
                                              {"sha": self.child, "force": False}))
        self.writes.append(body.copy())
        if self.revision != jobs.SWE410_TICKET:
            raise Hold("Non-fast-forward")
        self.revision = self.child
        return {}

    def read_commit(self, sha):
        self.store_reads.append(sha)
        if sha == jobs.SWE410_TICKET:
            return self.parent, self.owned
        if sha == self.child:
            return {"parents": [{"sha": jobs.SWE410_TICKET}]}, CLEAR
        raise Hold("Unknown fixture revision")

    def dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            event_path = Path(directory) / "event.json"
            event_path.write_text(json.dumps(self.event))
            with (patch.object(jobs, "LiveAPI", return_value=self.api),
                  patch.object(jobs, "verify_rules"), patch("cdec_live.verify_rules"),
                  patch.object(jobs.PublicGitRecord, "read_commit", side_effect=self.read_commit),
                  patch.object(jobs.time, "time", side_effect=lambda: self.now)):
                jobs.control(dict(self.env, GITHUB_EVENT_PATH=str(event_path)))

    def test_manual_control_appends_once_and_reads_back(self):
        self.dispatch()
        self.assertEqual(self.revision, self.child)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.workflow_reads, 2)
        self.assertEqual(self.store_reads[-2:], [self.child, jobs.SWE410_TICKET])
        with self.assertRaises(Hold):
            self.dispatch()
        self.assertEqual(len(self.writes), 1)

    def test_manual_authority_and_dispatch_identity(self):
        for target, key, bad in [
            (self.env, "SWE410_APPLY", ""), (self.event, "inputs", {"swe410_decision": "other"}),
            (self.env, "SWE410_CLEARANCE_ABSENT", "false"), (self.env, "SHARED_PROVIDER_HOLD", ""),
            (self.env, "SHARED_PROVIDER_HOLD", "true"), (self.env, "SWE410_RELEASE", self.child),
            (self.env, "GITHUB_WORKFLOW_SHA", self.child), (self.env, "GITHUB_ACTOR_ID", "124"),
            (self.event, "sender", {"id": 124}), (self.run, "triggering_actor", {"id": 124}),
            (self.run, "run_attempt", 2), (self.run, "workflow_id", 1), (self.run, "head_sha", self.child),
            (self.run, "event", "schedule"), (self.swe, "state", "active"),
        ]:
            with self.subTest(key=key, value=bad), patch.dict(target, {key: bad}), self.assertRaises(Hold):
                self.dispatch()
        self.assertEqual(self.writes, [])

    def test_stale_or_substituted_decision(self):
        decision = self.env["SWE410_APPLY"]
        for wrong in ["bad", decision.replace("manual-release-unknown", "release-unknown"),
                      decision.replace(jobs.SWE410_TICKET, self.child),
                      decision.replace(str(self.deadline), str(self.now)),
                      decision.replace(str(self.deadline), str(self.now + 7200))]:
            with (self.subTest(wrong=wrong), patch.dict(self.env, SWE410_APPLY=wrong),
                  patch.dict(self.event["inputs"], swe410_decision=wrong), self.assertRaises(Hold)):
                self.dispatch()
        self.assertEqual(self.writes, [])

    def test_history_ticket_owner_and_graph(self):
        for target, key, bad in [(self.old, "head_sha", self.source), (self.old, "run_attempt", 2),
                                 (self.page, "total_count", 3), (self.page["jobs"][0], "conclusion", "success"),
                                 (self.owned, "owner", dict(jobs.SWE410_OWNER, job=1)),
                                 (self.parent, "parents", [{"sha": self.child}])]:
            with self.subTest(key=key), patch.dict(target, {key: bad}), self.assertRaises(Hold):
                self.dispatch()
        self.assertEqual(self.writes, [])

    def test_revocation_or_expiry_during_object_preparation(self):
        for key in ("workflow", "expiry"):
            with self.subTest(key=key):
                if key == "workflow":
                    self.before_patch = lambda: self.swe.update(state="active")
                else:
                    self.swe["state"] = "disabled_manually"
                    self.before_patch = lambda: setattr(self, "now", self.deadline)
                with self.assertRaises(Hold):
                    self.dispatch()
        self.assertEqual(self.writes, [])

    def test_concurrent_tip_change_refused_without_retry(self):
        self.before_patch = lambda: setattr(self, "revision", "e" * 40)
        with self.assertRaises(Hold):
            self.dispatch()
        self.assertEqual(self.revision, "e" * 40)
        self.assertEqual(len(self.writes), 1)

    def test_producer_events_cannot_consume_the_incident_decision(self):
        for kind in ("swe", "reservoir"):
            with self.subTest(kind=kind):
                self.env.update(GITHUB_EVENT_NAME="workflow_run", CDEC_WAIT_SECONDS="15")
                self.event = {"action": "requested", "repository": {"id": jobs.REPO_ID},
                              "workflow_run": dict(path=jobs.PATHS[kind], head_repository={"id": jobs.REPO_ID},
                                                   head_branch="main", head_sha=self.source, id=321,
                                                   run_attempt=1, event="schedule", workflow_id=jobs.WORKFLOW_IDS[kind])}
                terminal = {"id": 1234, "status": "completed"}
                with (patch.object(jobs, "reconcile_swe410", side_effect=AssertionError("wrong route")),
                      patch.object(jobs, "checked_attempt", return_value=terminal) as attempt):
                    if kind == "swe":
                        with self.assertRaisesRegex(Hold, "Unexpected controller event"):
                            self.dispatch()
                        attempt.assert_not_called()
                    else:
                        self.dispatch()
                        attempt.assert_called_once()
        self.assertEqual(self.writes, [])

    def test_live_pause_read_is_writer_only(self):
        api = LiveAPI.__new__(LiveAPI)
        api.writer = False
        with self.assertRaisesRegex(Hold, "Invalid control API operation"):
            api("GET", "actions/workflows/288862661")
        api.writer = True
        for method, path in [("PATCH", "actions/workflows/288862661"), ("GET", "actions/workflows/1")]:
            with self.assertRaisesRegex(Hold, "Invalid control API operation"):
                api(method, path)


if __name__ == "__main__":
    unittest.main()
