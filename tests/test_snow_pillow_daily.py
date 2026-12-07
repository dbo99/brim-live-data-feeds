"""Offline slot tests and real libcurl requests to an ephemeral loopback fixture."""
from datetime import date, datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import os
import tempfile
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import snow_pillow_daily_gate as gate


class DailySlot(unittest.TestCase):
    def setUp(self):
        self.env = dict(SWE_CLEARANCE="schedule/2026-11-26/2026-11-30/" + "a"*40 + "/" + "b"*40 + "/123",
                        GITHUB_EVENT_NAME="schedule", SWE_CRON="20 22 * * *",
                        GITHUB_REPOSITORY="dbo99/brim-live-data-feeds", GITHUB_REF="refs/heads/main",
                        GITHUB_WORKFLOW_REF=f"dbo99/brim-live-data-feeds/{gate.WORKFLOW}@refs/heads/main",
                        GITHUB_RETENTION_DAYS="35", NRCS_HOLD="false", GITHUB_RUN_ATTEMPT="1")
        self.created = datetime(2026, 11, 27, 3, 30, tzinfo=timezone.utc)

    def test_delayed_event_uses_pacific_day(self):
        for phase in ("start", "acquire", "publish"):
            result = gate.slot(self.env, self.created, phase, self.created)
            self.assertEqual(result[-1], date(2026, 11, 26))

    def test_standing_day_84_delayed_duplicate_cron_and_water_year(self):
        env = dict(self.env, SWE_CLEARANCE=self.env["SWE_CLEARANCE"].replace(
            "schedule/2026-11-26/2026-11-30", "standing/2026-11-26"), SWE_CRON="47 23 * * *")
        later = self.created + timedelta(days=83)
        self.assertEqual(gate.slot(env, later, "acquire", later)[-1], later.astimezone(gate.PACIFIC).date())
        with self.assertRaisesRegex(ValueError, "headroom"):
            gate.slot(env, later.replace(hour=7, minute=15), "acquire", later)
        with self.assertRaisesRegex(ValueError, "Outside"):
            gate.slot(env, later.replace(year=2028), "start", later.replace(year=2028))
        with self.assertRaises(ValueError):
            gate.slot(dict(self.env, SWE_CRON=env["SWE_CRON"]), later, "start", later)

    def test_manual_button_and_crons_share_one_standing_slot(self):
        policy = self.env["SWE_CLEARANCE"].replace("schedule/2026-11-26/2026-11-30","standing/2026-11-26")
        manual = dict(self.env, SWE_CLEARANCE=policy+"/invalid", GITHUB_EVENT_NAME="workflow_dispatch", SWE_CRON="")
        with self.assertRaises(ValueError):
            gate.slot(dict(manual,SWE_CLEARANCE=policy), self.created, "start", self.created)
        updated = policy.replace("/123", "/after-123")
        for phase in ("start", "acquire", "publish"):
            expected = gate.slot(dict(self.env,SWE_CLEARANCE=updated), self.created, phase, self.created)
            for event,cron in (("workflow_dispatch",""),("schedule","47 23 * * *")):
                env = dict(self.env,SWE_CLEARANCE=updated,GITHUB_EVENT_NAME=event,SWE_CRON=cron)
                self.assertEqual(gate.slot(env,self.created,phase,self.created),expected)
                for overrides in (dict(NRCS_HOLD="true"),dict(GITHUB_RUN_ATTEMPT="2"),dict(SWE_CLEARANCE="")):
                    with self.assertRaises(ValueError):
                        gate.slot(dict(env,**overrides),self.created,phase,self.created)

    def test_blocked_cdec_before_manual_acquisition(self):
        from cdec_backoff import Hold, ORIGIN
        source = "a"*40
        policy = f"standing/2026-11-26/{source}/{'b'*40}/after-123"
        owner = dict(feed="reservoir",run=7,attempt=1,job=8,source=source)
        current = dict(id=9,workflow_id=gate.SWE_ID,head_sha=source,head_branch="main",
                       event="workflow_dispatch",run_attempt=1,status="in_progress",
                       created_at=self.created.isoformat(),run_number=12)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)/"env"
            env = dict(self.env,SWE_CLEARANCE=policy,GITHUB_EVENT_NAME="workflow_dispatch",
                       GITHUB_RUN_ID="9",GITHUB_SHA=source,GITHUB_ENV=str(output))
            with (patch.dict(os.environ,env),patch.object(gate,"git",return_value=source),
                  patch.object(gate,"github",return_value=current),patch.object(gate,"nonconflict"),
                  patch.object(gate,"standing_generation",return_value=("b"*40,False)),
                  patch.object(gate,"predecessor",return_value=False),
                  patch.object(gate,"datetime",wraps=datetime) as clock,patch.object(gate,"GitRecord") as store):
                clock.now.return_value=self.created
                for state in (dict(scope=ORIGIN,state="owned",owner=owner),
                              dict(scope=ORIGIN,state="unresolved",owner=owner,ticket="f"*40,spent_sha256="e"*64)):
                    store.return_value.read.return_value=("d"*40,state)
                    with self.assertRaises(Hold):
                        gate.main("acquire")
                    self.assertFalse(output.exists())

    def test_standing_overnight_arrivals_and_midnight_queue(self):
        standing = self.env["SWE_CLEARANCE"].replace("schedule/2026-11-26/2026-11-30", "standing/2026-12-03")
        env = dict(self.env, SWE_CLEARANCE=standing)
        for stamp in ("2026-12-04T11:06:38+00:00", "2026-12-04T11:41:18+00:00",
                      "2026-12-04T08:00:00+00:00"):
            created = datetime.fromisoformat(stamp)
            for phase in ("start", "acquire", "publish"):
                self.assertEqual(gate.slot(env, created, phase, created)[-1], date(2026, 12, 4))
                self.assertEqual(gate.fetch_cutoff(created, True), date(2026, 12, 3))
            with self.assertRaisesRegex(ValueError, "publish headroom"):
                gate.slot(env, created.replace(day=5, hour=8), "publish", created)
        nominal = created.replace(hour=22, minute=20)
        self.assertEqual(gate.fetch_cutoff(nominal, True), date(2026, 12, 4))

    def test_day_28_and_receipt_retention(self):
        env = dict(self.env, SWE_CLEARANCE=self.env["SWE_CLEARANCE"].replace(
            "2026-11-26/2026-11-30", "2026-11-01/2026-11-28"))
        late = datetime(2026, 11, 29, 3, 30, tzinfo=timezone.utc)
        self.assertEqual(gate.slot(env, late, "acquire", late)[-1], date(2026, 11, 28))
        with self.assertRaises(ValueError):
            gate.slot(env, late+timedelta(days=1), "start", late+timedelta(days=1))
        for short in ("", "34", "unknown"):
            with self.assertRaisesRegex(ValueError, "retention"):
                gate.slot(dict(env, GITHUB_RETENTION_DAYS=short), late, "acquire", late)
        workflow = (ROOT/gate.WORKFLOW).read_text()
        self.assertEqual([s.strip() for s in workflow.splitlines() if "retention-days:" in s],
                         ["retention-days: 2", "retention-days: 35"])
        self.assertIn("group: nrcs-provider-preparation", workflow)

    def test_only_enrolled_queued_peer_can_wait(self):
        reviewed, observed = "b"*40, "a"*40
        for wf, path in gate.QUEUED_WORKFLOWS.items():
            row = dict(id=11, workflow_id=wf, head_sha=observed, run_attempt=1,
                       head_branch="main", event="schedule", path=path, status="queued",
                       repository=dict(id=gate.REPO_ID), head_repository=dict(id=gate.REPO_ID))
            current = (ROOT / path).read_text()
            original = current.replace("group: nrcs-provider-preparation", "group: changed")
            self.assertNotEqual(current, original)

            def get(endpoint):
                if "/jobs?" in endpoint:
                    return dict(total_count=0, jobs=[])
                rows = [row] if endpoint == f"actions/workflows/{wf}/runs?per_page=100&status=queued" else []
                return dict(total_count=len(rows), workflow_runs=rows)

            def source(command, spec):
                self.assertEqual(command, "show")
                self.assertTrue(spec.endswith(":" + path))
                return old if spec.startswith(gate.PR104_SOURCE) else new if spec.startswith(reviewed) else current

            with self.subTest(workflow=wf), patch.object(gate, "git", side_effect=source):
                old, new = original, current
                gate.nonconflict(10, get, reviewed)
                old, new = current, original
                gate.nonconflict(10, get, reviewed)
                old = original
                with self.assertRaises(ValueError):
                    gate.nonconflict(10, get, reviewed)
                with self.assertRaises(ValueError):
                    gate.nonconflict(10, get)

    def test_reservoir_overlap_requires_reviewed_transport(self):
        row = dict(workflow_id=281942719, path=".github/workflows/build-cdec-reservoir-feed.yml",
                   event="schedule", head_branch="main", run_attempt=1, head_sha="a"*40,
                   repository=dict(id=1247282299), head_repository=dict(id=1247282299))
        with patch.object(gate, "git", return_value="") as diff:
            self.assertTrue(gate.controlled_reservoir(row, "b"*40))
            self.assertIn("scripts/cdec_control.R", diff.call_args.args)
            self.assertIn("scripts/build_cdec_reservoir_latest.R", diff.call_args.args)
            self.assertIn(row["path"], diff.call_args.args)
            self.assertFalse(gate.controlled_reservoir(dict(row, run_attempt=2), "b"*40))
            self.assertFalse(gate.controlled_reservoir(dict(row, head_branch="other"), "b"*40))
        with patch.object(gate, "git", return_value=row["path"]):
            self.assertFalse(gate.controlled_reservoir(row, "b"*40))

    def test_headroom_and_stale_day(self):
        midnight = self.created.replace(hour=8, minute=0)
        for phase, minutes in (("start", 80), ("acquire", 50), ("publish", 20)):
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                gate.slot(self.env, midnight - timedelta(minutes=minutes), phase, self.created)
        with self.assertRaises(ValueError):
            gate.slot(self.env, midnight + timedelta(hours=17), "acquire", self.created)

    def test_expiry_identity_and_holds(self):
        for key, value in dict(SWE_CLEARANCE="", SWE_CRON="other", NRCS_HOLD="true",
                               GITHUB_RUN_ATTEMPT="2", GITHUB_EVENT_NAME="workflow_dispatch",
                               GITHUB_REF="refs/heads/other").items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                gate.slot({**self.env, key: value}, self.created, "acquire", self.created)
        for dates in ("2026-11-20/2026-11-23", "2026-11-26/2026-12-24"):
            term = self.env["SWE_CLEARANCE"].replace("2026-11-26/2026-11-30", dates)
            with self.assertRaises(ValueError):
                gate.slot({**self.env, "SWE_CLEARANCE":term}, self.created, "acquire", self.created)

    def test_revocation_checked_live(self):
        gate.check_enabled(lambda _: {"state": "active"})
        with self.assertRaises(ValueError):
            gate.check_enabled(lambda _: {"state": "disabled_manually"})

    def test_shared_acquirer_versus_publisher(self):
        run = dict(id=15, workflow_id=281942719, head_sha="x", run_attempt=1, status="in_progress")
        job = dict(id=23, run_id=15, head_sha="x", run_attempt=1, name="prepare-candidate", status="completed", conclusion="success")
        jobs = [job, dict(job, id=24, name="publish-to-main", status="in_progress")]

        def get(path):
            if "/jobs?" in path:
                return dict(total_count=len(jobs), jobs=jobs)
            if path == "actions/workflows/281942719/runs?per_page=100&status=in_progress":
                return dict(total_count=1, workflow_runs=[run])
            return dict(total_count=0, workflow_runs=[])
        gate.nonconflict(13, get)
        job["status"] = "in_progress"
        with self.assertRaises(ValueError):
            gate.nonconflict(13, get)
        jobs.clear()
        with self.assertRaises(ValueError):
            gate.nonconflict(13, get)
        with self.assertRaises(ValueError):
            gate.nonconflict(13, lambda _: dict(total_count=1, workflow_runs=[]))

    def test_complete_scoped_inventories_and_truncation(self):
        reads = []

        def empty(path):
            reads.append(path)
            return dict(total_count=0, workflow_runs=[])

        gate.nonconflict(13, empty)
        expected = {f"actions/workflows/{wf}/runs?per_page=100&status={state}"
                    for wf in (288862661, 287560809, 398301342, 281942719)
                    for state in ("queued", "in_progress", "requested", "waiting", "pending")}
        self.assertCountEqual(reads, expected)
        rows = [dict(id=i, workflow_id=281942719, status="queued") for i in range(100)]
        for count, page in ((101, rows), (1, []), (2, [rows[0], rows[0]])):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "Incomplete GitHub inventory"):
                gate.nonconflict(13, lambda _: dict(total_count=count, workflow_runs=page))

    def test_inconsistent_filtered_rows_and_moving_run_refuse(self):
        workflow = gate.SWE_ID
        prefix = f"actions/workflows/{workflow}/runs?per_page=100&status="
        for observed in ([(workflow, "waiting")], [(1, "queued")],
                         [(workflow, "queued"), (workflow, "in_progress")]):
            responses = {prefix + requested: dict(id=13, workflow_id=wf, status=status)
                         for requested, (wf, status) in zip(("queued", "in_progress"), observed)}

            def get(path):
                rows = [responses[path]] if path in responses else []
                return dict(total_count=len(rows), workflow_runs=rows)

            with self.subTest(observed=observed), self.assertRaisesRegex(ValueError, "Inconsistent shared"):
                gate.nonconflict(13, get)


class GenerationChain(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(area.name)
        gate.git("init", "-q", "-b", "main")
        gate.git("config", "user.name", "Fixture")
        gate.git("config", "user.email", "fixture@example.invalid")
        gate.git("remote", "add", "origin", ".")
        path = Path(gate.SOURCE[0])
        path.parent.mkdir(parents=True)
        path.write_text("source fixture")
        for name in gate.PRODUCT:
            p = Path(name)
            p.parent.mkdir(parents=True, exist_ok=True)
            if name in (gate.PRODUCT[1], gate.PRODUCT[3]):
                p.write_text(json.dumps({"current_water_year": 2027, "fetch_end_date": "2026-11-25"}))
            else:
                p.write_text("product identity fixture")
        gate.git("add", ".")
        gate.git("commit", "-qm", "Accepted saved predecessor")
        self.anchor = gate.git("rev-parse", "HEAD")
        self.current = dict(id=57, run_number=409, run_attempt=1, head_sha=self.anchor,
                          head_branch="main", event="schedule", workflow_id=gate.SWE_ID,
                          created_at="2026-11-28T02:00:00Z", status="in_progress")
        self.prior = dict(self.current, id=32, run_number=408, status="completed", conclusion="success",
                        created_at="2026-11-27T01:00:00Z")
        self.anchor_run = dict(self.prior, id=31, run_number=407, created_at="2026-11-25T22:20:00Z")
        self.prep = dict(id=11, run_id=32, head_sha=self.anchor, run_attempt=1, status="completed",
                       name="prepare-candidate", conclusion="success",
                       steps=[dict(name=gate.BUILD, conclusion="success")])
        self.pub = dict(self.prep, id=12, name="publish-to-main", steps=[])
        self.artifacts = []

    def get(self, path):
        if "/artifacts?" in path:
            return dict(total_count=len(self.artifacts), artifacts=self.artifacts)
        return dict(total_count=2, jobs=[self.prep, self.pub])

    def history(self):
        return gate.generation(self.anchor, self.anchor,
                               [self.anchor_run, self.prior, self.current],
                               self.current, self.anchor_run, self.get)

    def test_predecessor_successor_and_drift(self):
        day = date(2026, 11, 26)
        gate.predecessor(self.anchor, self.anchor, self.anchor, day)
        for stale in (day - timedelta(days=1), date(2027, 10, 1)):
            with self.assertRaises(ValueError):
                gate.predecessor(self.anchor, self.anchor, self.anchor, stale)
        for f in (gate.PRODUCT[1], gate.PRODUCT[3]):
            data = json.loads(Path(f).read_text())
            data["fetch_end_date"] = day.isoformat()
            Path(f).write_text(json.dumps(data))
        gate.git("commit", "-qam", "Update snow pillow SWE latest feed (run 32)")
        published = gate.git("rev-parse", "HEAD")
        self.artifacts = [dict(id=100, name=gate.RECEIPT+published, expired=False)]
        self.assertEqual(self.history(), published)
        gate.predecessor(self.anchor, published, published, day + timedelta(days=1))
        with self.assertRaises(ValueError):
            gate.predecessor(self.anchor, published, published, day)
        with self.assertRaises(ValueError):
            gate.predecessor(self.anchor, self.anchor, published, day + timedelta(days=1))
        Path(gate.SOURCE[0]).write_text("drift")
        gate.git("commit", "-qam", "Source drift")
        with self.assertRaises(subprocess.CalledProcessError):
            gate.predecessor(self.anchor, published, gate.git("rev-parse", "HEAD"), day + timedelta(days=1))

    def test_standing_reconciles_same_day_noop_and_bounded_rollover(self):
        import hashlib
        # The latest successful acquisition was a publisher no-op. Its held
        # product date is older, but its charged day still cannot be acquired again.
        clearance = f"standing/2026-11-01/{self.anchor}/{self.anchor}/1"
        prior = dict(self.prior, run_number=550, created_at="2027-01-12T23:21:00Z")
        failed = dict(prior, id=54, run_number=551, conclusion="failure", created_at="2027-01-13T00:30:00Z")
        current = dict(self.current, run_number=552, created_at="2027-01-13T01:00:00Z")
        names = [gate.BUILD, "Validate and describe Snow Pillow candidate artifact",
                 "Upload validated Snow Pillow publication candidate"]
        pub_names = ["Verify SWE term and predecessor before publication",
                     "Reconcile and publish Snow Pillow candidate onto current main",
                     "Read back the published generation", "Retain the verified generation for successor admission"]
        def steps(names, outcome):
            return [dict(name=n, conclusion=outcome, status="completed", number=i+1) for i,n in enumerate(names)]
        self.prep["steps"] = steps(names, "success")
        self.pub["steps"] = steps(pub_names, "success")
        stopped = dict(self.prep, id=60, run_id=54, conclusion="failure", steps=steps(names, "skipped"))
        skipped = dict(self.pub, id=61, run_id=54, conclusion="skipped", steps=[])
        digest = hashlib.sha256(clearance.encode()).hexdigest()
        receipt = dict(id=92, name=gate.RECEIPT+self.anchor+"-"+digest, expired=False)
        history = [current, failed, prior]
        # The API serves at most 100 recent rows. The bootstrap run is hundreds
        # of runs back and would refuse if requested.
        history.extend(dict(prior,id=700+i,run_number=549-i) for i in range(97))
        def get(path):
            if path.endswith("/runs?per_page=100"):
                return dict(total_count=552, workflow_runs=history)
            if path.endswith("/54/jobs?filter=all&per_page=100"):
                return dict(total_count=2, jobs=[stopped, skipped])
            if path.endswith("/32/jobs?filter=all&per_page=100"):
                return dict(total_count=2, jobs=[self.prep,self.pub])
            if path.endswith("/32/artifacts?per_page=100"):
                return dict(total_count=1, artifacts=[receipt])
            self.fail("Unexpected historical read "+path)
        def admit(phase="start"):
            with patch.dict(os.environ, SWE_CLEARANCE=clearance):
                return gate.standing_generation(self.anchor,self.anchor,1,date(2026,11,1),current,get,phase)
        self.assertEqual(admit(), (self.anchor, True))
        with patch.dict(current,created_at="2027-01-16T01:00:00Z"):
            self.assertEqual(admit(), (self.anchor, False))
        with patch.dict(failed,conclusion="success"), patch.dict(stopped,conclusion="success"):
            self.assertEqual(admit(), (self.anchor, True))
            with patch.dict(current,created_at="2027-01-16T01:00:00Z"):
                self.assertEqual(admit(), (self.anchor, False))
        for change in ({"conclusion":"success"},{"conclusion":"cancelled"}):
            with patch.dict(stopped["steps"][0],change), self.assertRaisesRegex(ValueError,"spending"):
                admit()
        with patch.dict(stopped["steps"][0],status="in_progress"), self.assertRaisesRegex(ValueError,"terminal steps"):
            admit()
        for change in ({"expired":True},{"name":gate.RECEIPT+self.anchor+"-"+"0"*64}):
            with patch.dict(receipt,change), self.assertRaisesRegex(ValueError,"receipt"):
                admit()
        for change in ({"run_number":545},{"run_attempt":2},{"status":"in_progress"}):
            with patch.dict(failed,change), self.assertRaises(ValueError):admit()
        with patch.dict(self.pub["steps"][2],conclusion="skipped"), self.assertRaisesRegex(ValueError,"readback"):
            admit()
        history[-1] = dict(current, id=11000, run_number=553)
        with self.assertRaisesRegex(ValueError, "superseded"): admit()

    def test_settled_events_share_day_and_authenticate_publisher_readback(self):
        import hashlib
        policy = f"standing/2026-11-26/{self.anchor}/{self.anchor}/after-31"
        identity = dict(path=gate.WORKFLOW, repository=dict(id=gate.REPO_ID),
                        head_repository=dict(id=gate.REPO_ID))
        current = dict(self.current, **identity, created_at="2026-11-27T02:00:00Z")
        prior = dict(self.prior, **identity)
        boundary = dict(self.anchor_run, **identity)
        marker = "Retain SWE generation " + self.anchor + "-" + hashlib.sha256(policy.encode()).hexdigest()
        def steps(names):
            return [dict(number=i, status="completed", name=n, conclusion="success")
                    for i, n in enumerate(names, 1)]
        self.prep["steps"] = steps(gate.CANDIDATE_STEPS)
        self.pub["steps"] = steps(("Verify SWE term and predecessor before publication",
                                   "Reconcile and publish Snow Pillow candidate onto current main",
                                   "Read back the published generation", marker))
        rows = [current, prior, boundary]
        def get(path):
            if path == f"actions/workflows/{gate.SWE_ID}/runs?per_page=100":
                return dict(total_count=len(rows), workflow_runs=rows)
            if path == "actions/runs/32/jobs?filter=all&per_page=100":
                return dict(total_count=2, jobs=[self.prep, self.pub])
            if path == "actions/runs/99/jobs?filter=all&per_page=100":
                return dict(total_count=1, jobs=[dict(self.prep,run_id=99,status=waiting_status)])
            self.fail("Unexpected historical or artifact read " + path)
        def admit():
            with patch.dict(os.environ, SWE_CLEARANCE=policy):
                return gate.standing_generation(self.anchor, self.anchor, 31, date(2026,11,26),
                                                current, get, "acquire")
        for earlier, later in (("schedule", "workflow_dispatch"), ("workflow_dispatch", "schedule")):
            prior["event"], current["event"] = earlier, later
            self.assertEqual(admit(), (self.anchor, True))
            with patch.dict(current, created_at="2026-11-28T02:00:00Z"):
                self.assertEqual(admit(), (self.anchor, False))
        with patch.dict(self.pub["steps"][-1], name=marker[:-1]), self.assertRaisesRegex(ValueError, "readback"):
            admit()
        for field in (dict(status="in_progress"), dict(run_attempt=2), dict(path="other"),
                      dict(head_repository=dict(id=42)), dict(conclusion="cancelled")):
            with patch.dict(prior, field), self.assertRaises(ValueError):
                admit()
        pending = dict(current, id=99, run_number=current["run_number"]+1, status="queued")
        rows.insert(0, pending)
        with patch.object(gate, "queued_under_lock", return_value=True):
            self.assertEqual(admit(), (self.anchor, True))
            with patch.dict(pending, status="in_progress"):
                waiting_status = "pending"
                self.assertEqual(admit(), (self.anchor, True))
                waiting_status = "in_progress"
                with self.assertRaisesRegex(ValueError, "superseded"):
                    admit()
            with patch.dict(pending, workflow_id=398301342), self.assertRaisesRegex(ValueError, "superseded"):
                admit()
        with patch.object(gate, "queued_under_lock", return_value=False), self.assertRaisesRegex(ValueError, "superseded"):
            admit()
        rows.pop(0)
        rows.remove(prior)
        with self.assertRaisesRegex(ValueError, "history"):
            admit()

    def test_settlement_handles_release_without_accepting_post_release_drift(self):
        Path(gate.SOURCE[0]).write_text("new reviewed source")
        gate.git("commit", "-qam", "Release changed source")
        source = gate.git("rev-parse", "HEAD")
        identity = dict(path=gate.WORKFLOW, repository=dict(id=gate.REPO_ID),
                        head_repository=dict(id=gate.REPO_ID))
        current = dict(self.current, **identity, head_sha=source)
        boundary = dict(self.prior, **identity, conclusion="failure")
        rows = [current, boundary]
        def get(path):
            self.assertEqual(path, f"actions/workflows/{gate.SWE_ID}/runs?per_page=100")
            return dict(total_count=len(rows), workflow_runs=rows)
        policy = f"standing/2026-11-27/{source}/{self.anchor}/after-32"
        def admit():
            with patch.dict(os.environ, SWE_CLEARANCE=policy):
                return gate.standing_generation(source, self.anchor, 32, date(2026,11,27), current,get,"start")
        self.assertEqual(admit(), (self.anchor, False))
        with patch.dict(boundary, created_at=current["created_at"]), self.assertRaisesRegex(ValueError, "checkpoint"):
            admit()
        current["run_number"] += 1
        rows.insert(1,dict(boundary,id=40,run_number=current["run_number"]-1))
        with self.assertRaisesRegex(ValueError, "Unreviewed post-checkpoint"):
            admit()

    def test_checked_in_source_before_standing_activation(self):
        # An old publication is followed by a source-only release and a
        # disabled scheduled opportunity before the new policy starts.
        bootstrap = self.anchor
        Path(gate.SOURCE[0]).write_text("reviewed standing workflow")
        gate.git("commit","-qam","Reviewed source release")
        reviewed = gate.git("rev-parse","HEAD")
        start = date(2026,11,27)
        current = dict(self.current,head_sha=reviewed)
        skipped = dict(self.prior, head_sha=reviewed, conclusion="skipped")
        label = bootstrap
        def get(path):
            if path.endswith("/runs?per_page=100"):
                return dict(total_count=3,workflow_runs=[current,skipped,self.anchor_run])
            row = self.anchor_run if "/31/" in path else skipped
            if "/artifacts?" in path:
                return dict(total_count=1,artifacts=[dict(id=81,name=gate.RECEIPT+label,expired=False)])
            names = [gate.CANDIDATE_STEPS,("Verify SWE term and predecessor before publication",
                     "Reconcile and publish Snow Pillow candidate onto current main","Read back the published generation",
                     "Retain the verified generation for successor admission")]
            records=[]
            for i,(job,steps) in enumerate(zip((self.prep,self.pub),names)):
                records.append(dict(job, id=80+i,run_id=row["id"],head_sha=row["head_sha"],conclusion=row["conclusion"],
                    steps=[] if row is skipped else [dict(number=i+1,name=n,status="completed",conclusion="success")
                                                    for i,n in enumerate(steps)]))
            return dict(total_count=2,jobs=records)
        with patch.dict(os.environ,SWE_CLEARANCE="offline fixture"):
            for old_source in (reviewed,bootstrap):
                with patch.dict(skipped,head_sha=old_source):
                    self.assertEqual(gate.standing_generation(reviewed,bootstrap,31,start,current,get,"start"),
                                     (bootstrap,False))

        # A standing predecessor has a digest-qualified receipt from its own policy.
        prior_digest = "a"*64
        label = bootstrap + "-" + prior_digest
        base = f"standing/2026-11-27/{reviewed}/{bootstrap}/31"
        for suffix, accepted in (("", False), (";anchor_policy=" + "b"*64, False),
                                 (";anchor_policy=" + prior_digest, True),
                                 (";anchor_policy=" + prior_digest + ";anchor_policy=" + "b"*64, False)):
            with self.subTest(suffix=suffix), patch.dict(os.environ, SWE_CLEARANCE=base+suffix):
                if accepted:
                    self.assertEqual(gate.standing_generation(reviewed,bootstrap,31,start,current,get,"start"),
                                     (bootstrap,False))
                else:
                    with self.assertRaises(ValueError):
                        gate.standing_generation(reviewed,bootstrap,31,start,current,get,"start")

    def test_previous_standing_closure_and_unspent_evidence(self):
        # Keep the original product and its receipt while two source releases
        # change the producer. No intermediate publication is available.
        for contents in ("previous collector", "current collector"):
            Path(gate.SOURCE[0]).write_text(contents)
            gate.git("commit", "-qam", contents)
        current_source = gate.git("rev-parse", "HEAD")
        previous_source = gate.git("rev-parse", "HEAD^")
        refused = dict(self.prior, head_sha=previous_source, conclusion="failure")
        current = dict(self.current, head_sha=current_source)
        artifacts = []

        def get(path):
            if path.endswith("/runs?per_page=100"):
                return dict(total_count=3, workflow_runs=[current, refused, self.anchor_run])
            if path.endswith("/32/artifacts?per_page=100"):
                return dict(total_count=len(artifacts), artifacts=artifacts)
            self.fail(path)

        def steps(names, result):
            return [dict(name=n, number=i+1, status="completed", conclusion=result)
                    for i, n in enumerate(names)]

        def completed(run, _):
            if run["id"] == refused["id"]:
                return (dict(conclusion="failure", steps=steps(gate.CANDIDATE_STEPS, "skipped")),
                        dict(conclusion="skipped", steps=[]))
            publish = ("Verify SWE term and predecessor before publication",
                       "Reconcile and publish Snow Pillow candidate onto current main",
                       "Read back the published generation", "Retain the verified generation for successor admission")
            return (dict(conclusion="success", steps=steps(gate.CANDIDATE_STEPS, "success")),
                    dict(conclusion="success", steps=steps(publish, "success")))

        def admit():
            return gate.standing_generation(current_source, self.anchor, self.anchor_run["id"],
                                            date(2026, 11, 26), current, get, "start")

        with (patch.dict(os.environ, SWE_CLEARANCE="standing/fixture"),
              patch.object(gate, "PR96", self.anchor), patch.object(gate, "PREVIOUS_SPEND_SOURCE", self.anchor),
              patch.object(gate, "PR102_SOURCE", previous_source),
              patch.object(gate, "completed_jobs", side_effect=completed),
              patch.object(gate, "generation_label", return_value=self.anchor)):
            self.assertEqual(admit(), (self.anchor, False))
            artifacts.append(dict(id=2001))
            with self.assertRaisesRegex(ValueError, "Conflicting evidence"):
                admit()
            with patch.object(gate, "PR102_SOURCE", self.anchor), self.assertRaisesRegex(ValueError, "Unreviewed"):
                admit()

    def test_standing_workflow_provider_free_duplicate_and_revocation(self):
        workflow = (ROOT/gate.WORKFLOW).read_text()
        prep, publish = workflow.split("  publish-to-main:")
        for step in prep.split("      - name: ")[3:]:
            self.assertIn("steps.gate.outputs.already_spent != 'true'",step.splitlines()[1])
        self.assertIn("needs.prepare-candidate.outputs.already_spent != 'true'",publish)
        self.assertIn("47 23 * * *",prep)
        self.assertIn("20 22 * * *",prep)
        current = self.current
        authority = f"standing/2026-11-01/{self.anchor}/{self.anchor}/1"
        created = gate.created_at(current)
        env = dict(GITHUB_SHA=self.anchor, GITHUB_RUN_ID=str(current["id"]), SWE_CLEARANCE=authority,
                   GITHUB_EVENT_NAME="schedule", SWE_CRON="47 23 * * *", GITHUB_REPOSITORY="dbo99/brim-live-data-feeds",
                   GITHUB_REF="refs/heads/main", GITHUB_WORKFLOW_REF=f"dbo99/brim-live-data-feeds/{gate.WORKFLOW}@refs/heads/main",
                   GITHUB_RETENTION_DAYS="90", NRCS_HOLD="false", GITHUB_RUN_ATTEMPT="1",
                   GITHUB_ENV="runner.env",GITHUB_OUTPUT="runner.out",RUNNER_TEMP=".")
        def get(path):
            if path == f"actions/runs/{current['id']}":return current
            if path == f"actions/workflows/{gate.SWE_ID}":return dict(state="active")
            self.fail("Unexpected API read "+path)
        with patch.dict(os.environ,env), patch.object(gate,"github",get), \
                patch.object(gate,"standing_generation",return_value=(self.anchor,True)), \
                patch.object(gate,"datetime",wraps=datetime) as clock:
            clock.now.return_value=created
            gate.main("start")
            self.assertEqual(Path("runner.out").read_text(),"already_spent=true\n")
            self.assertFalse(Path("runner.env").exists())
            with self.assertRaisesRegex(ValueError,"already spent"):gate.main("acquire")
            with patch.object(gate,"check_enabled",side_effect=ValueError("revoked")),self.assertRaisesRegex(ValueError,"revoked"):
                gate.main("start")
            with patch.dict(os.environ,SWE_PREDECESSOR_GENERATION=self.anchor):
                gate.main("receipt")
                label=Path("runner.out").read_text().splitlines()[-1]
                import hashlib
                self.assertEqual(label,"generation="+self.anchor+"-"+hashlib.sha256(authority.encode()).hexdigest())

    def test_normal_entry_points_with_late_event(self):
        now = datetime(2026, 11, 28, 2, 15, tzinfo=timezone.utc)
        current = dict(self.current, run_number=408)
        env = dict(GITHUB_SHA=self.anchor, GITHUB_RUN_ID=str(current["id"]),
                   SWE_CLEARANCE=f"schedule/2026-11-27/2026-11-30/{self.anchor}/{self.anchor}/31",
                   GITHUB_EVENT_NAME="schedule", SWE_CRON="20 22 * * *",
                   GITHUB_REPOSITORY="dbo99/brim-live-data-feeds", GITHUB_REF="refs/heads/main",
                   GITHUB_WORKFLOW_REF=f"dbo99/brim-live-data-feeds/{gate.WORKFLOW}@refs/heads/main",
                   GITHUB_RETENTION_DAYS="35", NRCS_HOLD="false", GITHUB_RUN_ATTEMPT="1", GITHUB_ENV="runner.env",
                   GITHUB_OUTPUT="runner.out", RUNNER_TEMP=".")

        def get(path):
            if path == "actions/runs/57":
                return current
            if path == "actions/runs/31":
                return self.anchor_run
            if path.startswith(f"actions/workflows/{gate.SWE_ID}/runs?created="):
                return dict(total_count=2, workflow_runs=[self.anchor_run, current])
            if path.startswith("actions/workflows/") and "/runs?per_page=100&status=" in path:
                return dict(total_count=0, workflow_runs=[])
            if path == f"actions/workflows/{gate.SWE_ID}":
                return dict(state="active")
            self.fail(f"Unexpected API path {path}")
        with patch.dict(os.environ, env), patch.object(gate, "github", get), \
                patch.object(gate, "datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            for path in (gate.PRODUCT[1], gate.PRODUCT[3]):
                candidate = Path("snow-pillow-candidate/candidate") / path
                candidate.parent.mkdir(parents=True, exist_ok=True)
                candidate.write_text(json.dumps({"fetch_end_date": "2026-11-27"}))
            for phase in ("start", "acquire", "publish"):
                gate.main(phase)
            self.assertEqual(Path("runner.env").read_text().splitlines(),
                             ["SNOW_PILLOW_FETCH_END_DATE=2026-11-27",
                              f"SWE_PREDECESSOR_GENERATION={self.anchor}"])
            candidate.write_text(json.dumps({"fetch_end_date": "2026-11-26"}))
            with self.assertRaisesRegex(ValueError, "candidate fetch cutoff"):
                gate.main("publish")
            with patch.dict(os.environ, SWE_PREDECESSOR_GENERATION=self.anchor):
                gate.main("receipt")
            self.assertEqual(Path("swe-generation.txt").read_text().strip(), self.anchor)

    def test_day28_requires_complete_unexpired_generation_chain(self):
        first = datetime(2026, 11, 1, 23, tzinfo=timezone.utc)
        anchor = dict(self.anchor_run, created_at=(first-timedelta(days=1)).isoformat())
        history = [anchor]
        for i in range(27):
            history.append(dict(self.prior, id=100+i, run_number=408+i,
                                created_at=(first+timedelta(days=i)).isoformat()))
        current = dict(self.current, run_number=435, created_at=(first+timedelta(days=27)).isoformat())
        history.append(current)
        expired = set()

        def get(path):
            ident = int(path.split("/")[2])
            if "/artifacts?" in path:
                return dict(total_count=1, artifacts=[dict(id=ident, name=gate.RECEIPT+self.anchor,
                                                          expired=ident in expired)])
            return dict(total_count=2, jobs=[dict(j, run_id=ident) for j in (self.prep,self.pub)])
        def admit(rows):
            return gate.generation(self.anchor,self.anchor,rows,current,anchor,get)

        self.assertEqual(admit(history), self.anchor)  # 27 accounted no-op acquisitions
        expired.add(100)
        with self.assertRaisesRegex(ValueError, "Missing SWE publication readback"):
            admit(history)
        expired.clear()
        with self.assertRaisesRegex(ValueError, "Incomplete SWE history"):
            admit(history[:12]+history[13:])
        with patch.dict(history[-2],created_at=current["created_at"]),self.assertRaises(ValueError):
            admit(history)

    def test_missing_historical_run_refused(self):
        self.current["run_number"] += 1
        with self.assertRaisesRegex(ValueError, "Incomplete SWE history"):
            self.history()

    def test_noop_spends_once_and_keeps_last_good(self):
        self.artifacts = [dict(id=100, name=gate.RECEIPT + self.anchor, expired=False)]
        self.assertEqual(self.history(), self.anchor)
        self.current["created_at"] = self.prior["created_at"]
        with self.assertRaisesRegex(ValueError, "already acquired"):
            self.history()

    def test_incomplete_receipt_and_interrupted_spending(self):
        with self.assertRaises(ValueError):
            self.history()
        self.pub["conclusion"] = "skipped"
        self.prior["conclusion"] = "failure"
        self.prep["steps"][0]["conclusion"] = "cancelled"
        with self.assertRaises(ValueError):
            self.history()
        self.prep["steps"][0]["conclusion"] = "skipped"
        with self.assertRaises(ValueError):
            self.history()  # Missing the other spending-boundary evidence.
        self.prep["conclusion"] = "failure"
        self.prep["steps"].extend(dict(name=n, conclusion="skipped") for n in
                                  ("Validate and describe Snow Pillow candidate artifact",
                                   "Upload validated Snow Pillow publication candidate"))
        self.assertEqual(self.history(), self.anchor)
        self.pub["steps"] = [dict(name="unexpected", conclusion="success")]
        with self.assertRaises(ValueError):
            self.history()


class FailureAccounting(unittest.TestCase):
    """Exercise the real FIFO supervisor and R transport with in-memory transfers."""
    owner = dict(feed="swe",run=100,attempt=1,job=90,source="a"*40)

    def supervise(self, command, feed="swe", deny=False):
        from cdec_backoff import CLEAR, Hold
        from cdec_supervise import run_collector
        import cdec_live_jobs as live
        owner = dict(self.owner, feed=feed)
        class Store:
            ticket = final = None
            rev = "1"*40
            state = CLEAR
            def read(self):
                return self.rev, self.state
            def tip(self):
                return self.rev
            def replace(self, expected, value):
                if deny: raise Hold("fixture control unavailable")
                assert self.rev == expected
                self.state = value
                self.rev = ("2" if value["state"] == "owned" else "3")*40
                if value["state"] == "owned": self.ticket = self.rev
                else: self.final = value["state"]
                return self.rev
        store = Store()
        with tempfile.TemporaryDirectory() as temp, patch.object(live, "upload_ready") as upload:
            env = dict(PATH=os.environ["PATH"], HOME=temp)
            rc = run_collector(store, owner, ["Rscript","--vanilla",*command], env,
                failed_exit=lambda sess, code: live.retain_failed_swe({},store,sess,code),
                cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if upload.called:
                name, _, raw = upload.call_args.args
                self.assertEqual((name,upload.call_args.kwargs), (live.spend_name(owner),dict(days=35)))
                self.assertEqual(upload.call_count,1)
            else: raw = None
        return rc,store,raw

    def test_clearance_absent_scheduled_parent_and_queue_identity(self):
        self.assertEqual(gate.QUEUED_WORKFLOWS[gate.SWE_ID], gate.WORKFLOW)
        skipped = dict(conclusion="skipped",steps=[])
        for overall in ("skipped","success"):
            self.assertTrue(gate.skipped_acquisition(dict(conclusion=overall),skipped,skipped,standing=True))
        self.assertFalse(gate.skipped_acquisition(dict(conclusion="cancelled"),skipped,skipped,standing=True))
        self.assertFalse(gate.skipped_acquisition(dict(conclusion="success"),skipped,
                                                   dict(conclusion="success",steps=[]),standing=True))

    def test_ordinary_exit_retains_full_unmeasured_reservation(self):
        from cdec_session import spend_totals, BODY_LIMIT
        body = ('source("scripts/snow_pillow_daily_http.R"); '
                'h <- snow_daily_http(function(...) quit(save="no",status=75)); '
                'h$get("https://cdec.water.ca.gov/dynamicapp/req/JSONDataServlet?fixture",1)')
        rc,store,raw = self.supervise(["-e", body])
        self.assertEqual(rc,75)
        r = json.loads(raw)
        self.assertEqual(r["owner"],self.owner)
        self.assertEqual(r["exit"],75)
        self.assertEqual(r["ticket"],store.tip())
        self.assertIsNone(r["disposition"])
        self.assertFalse(r["control_refused"])
        self.assertEqual(r["transfers"],[["CDEC",-1,0,"no_measurement","unknown",False]])
        self.assertEqual(spend_totals(r["transfers"]), ({"NRCS":0,"CDEC":1},0,BODY_LIMIT))
        self.assertEqual(store.state["state"],"owned")

    def test_transport_exception_and_control_exchange_are_distinct(self):
        body = ('source("scripts/snow_pillow_daily_http.R"); '
                'h <- snow_daily_http(function(...) stop("private-fixture")); '
                'h$get("https://cdec.water.ca.gov/dynamicapp/req/JSONDataServlet?fixture",1)')
        rc,store,raw = self.supervise(["-e",body])
        self.assertNotEqual(rc,0)
        self.assertNotIn(b"private-fixture",raw)
        self.assertEqual(json.loads(raw)["transfers"],[["CDEC",-1,0,"transport_error","unknown",False]])
        self.assertEqual(store.state["state"],"owned")
        rc,_,raw = self.supervise(["-e",body],deny=True)
        self.assertNotEqual(rc,0)
        self.assertTrue(json.loads(raw)["control_refused"])
        self.assertEqual(json.loads(raw)["transfers"],[])

    def test_swe_science_and_reservoir_success_still_release(self):
        with tempfile.TemporaryDirectory() as temp:
            for scenario, feed in (("swe-data","swe"),("redirect-clean","reservoir")):
                with self.subTest(scenario=scenario):
                    rc, store, raw = self.supervise(
                        ["tests/cdec_backoff/driver.R",scenario,str(Path(temp)/scenario)],feed)
                    self.assertEqual(rc,0)
                    self.assertIsNone(raw)
                    self.assertEqual(store.final,"clear")

    def failed_jobs(self):
        run = dict(id=100, run_number=410, run_attempt=1, head_sha="a"*40, conclusion="failure")
        prep = dict(id=90,conclusion="failure",steps=[dict(name=n,number=i+1,status="completed",
            started_at="2026-12-04T10:00:00Z",completed_at="2026-12-04T10:01:00Z",conclusion=c)
            for i,(n,c) in enumerate(zip(gate.CANDIDATE_STEPS,("failure","skipped","skipped")))])
        pub = dict(conclusion="skipped",steps=[])
        return run,prep,pub

    def artifact(self, raw):
        import hashlib
        from cdec_live_jobs import spend_name
        return dict(id=77,name=spend_name(self.owner),created_at="2026-12-04T10:00:05Z",
            size_in_bytes=len(raw),digest="sha256:"+hashlib.sha256(raw).hexdigest(),expired=False,
            workflow_run=dict(id=100,head_sha="a"*40,head_branch="main",
                              repository_id=gate.REPO_ID,head_repository_id=gate.REPO_ID))

    def verify(self, raw, *, changes=None, absent=False, pub=None):
        run,prep,skipped = self.failed_jobs()
        row = self.artifact(raw)
        row.update(changes or {})
        rows = [] if absent else [row]
        gate.spent_failure(run,prep,pub or skipped,lambda path: dict(total_count=len(rows),artifacts=rows),
                           download=lambda key:raw, now=500)

    def measured_exit(self):
        body = ('source("scripts/snow_pillow_daily_http.R"); '
                'h <- snow_daily_http(function(...) list(status_code=200L,content=charToRaw("0"),'
                'headers=charToRaw("HTTP/1.1 200 OK\\r\\n\\r\\n"))); '
                'h$get("https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data?fixture",1);'
                'quit(save="no",status=11)')
        rc,_,raw = self.supervise(["-e",body])
        self.assertEqual(rc,11)
        return raw

    def test_authentic_receipt_identity_completeness_and_backoff(self):
        from cdec_backoff import Hold
        raw = self.measured_exit()
        self.verify(raw)
        for row in (dict(expired=True),dict(name="wrong"),dict(digest="sha256:"+"0"*64),
                    dict(created_at="2026-12-04T09:59:00Z")):
            with self.subTest(row=row), self.assertRaises(ValueError):self.verify(raw,changes=row)
        with self.assertRaises(ValueError): self.verify(raw,absent=True)
        with self.assertRaises(ValueError): self.verify(raw,pub=dict(conclusion="success",steps=[]))
        rec=json.loads(raw)
        for fields in (dict(owner=dict(self.owner,attempt=2)),dict(owner=dict(self.owner,source="b"*40)),
                       dict(owner=dict(self.owner,job=91)),dict(accounting_error=True),
                       dict(transfers=[["CDEC",-1,0,"no_measurement","unknown",False]]),
                       dict(transfers=[["NRCS",1,429,"ok",501,True]]),
                       dict(transfers=[["NRCS",1,429,"ok","indefinite",True]]),
                       dict(transfers=[["NRCS",1,429,"ok","none",True]])):
            with self.subTest(fields=fields),self.assertRaises((ValueError,Hold)):
                self.verify(gate.encode(dict(rec,**fields)))
        self.verify(gate.encode(dict(rec,transfers=[["NRCS",1,429,"ok",499,True]])))

    def test_cdec_429_failure_requires_expiry_and_durable_terminal(self):
        from cdec_backoff import Hold, CLEAR
        from cdec_live import export_terminal
        from cdec_live_jobs import terminal_label, end_prefix, READY_DIGEST
        with tempfile.TemporaryDirectory() as temp:
            rc,store,raw = self.supervise(["tests/cdec_backoff/driver.R","swe-refuse",str(Path(temp)/"reads")])
        self.assertNotEqual(rc,0)
        state = export_terminal(store.state)
        rec = json.loads(raw)
        self.assertEqual((state["state"],rec["disposition"]),("hold","hold"))
        self.assertEqual(rec["transfers"][0][:4],["CDEC",4,429,"ok"])
        self.assertTrue(rec["transfers"][0][5])
        ticket, child = rec["ticket"],store.tip()
        run,prep,pub = self.failed_jobs()
        artifact = self.artifact(raw)
        label = terminal_label(gate.encode(dict(ticket=ticket,record=state)))
        signal = dict(artifact,id=78,name=end_prefix(self.owner)+label.replace(" ","_"),
                      size_in_bytes=6,digest="sha256:"+READY_DIGEST)
        def get(path):
            if path.startswith("actions/runs/100/artifacts?"):
                return dict(total_count=2,artifacts=[artifact,signal])
            if path.startswith("compare/"):
                return dict(status="ahead",merge_base_commit=dict(sha=ticket),commits=[dict(sha=child)])
            self.fail(path)
        from unittest.mock import Mock
        reader=Mock()
        reader.read.return_value=(child,state)
        reader.read_commit.side_effect=lambda rev: (
            (dict(sha=child,parents=[dict(sha=ticket)]),state) if rev == child else
            (dict(sha=ticket),dict(scope=CLEAR["scope"],state="owned",owner=self.owner)))
        with patch.object(gate,"GitRecord",return_value=reader):
            later=max(state["until"],rec["transfers"][0][4])+1
            gate.spent_failure(run,prep,pub,get,download=lambda i:raw,now=later)
            with self.assertRaises((ValueError,Hold)):
                gate.spent_failure(run,prep,pub,get,download=lambda i:raw,now=state["observed"])
            with patch.dict(signal,digest="sha256:"+"0"*64),self.assertRaises(Hold):
                gate.spent_failure(run,prep,pub,get,download=lambda i:raw,now=later)

    def test_spent_day_keeps_last_published_generation(self):
        _,prep,pub=self.failed_jobs()
        anchor_id=98
        def event(i,ordinal,creation,**kw):
            row=dict(id=i,run_number=ordinal,head_branch="main",head_sha="a"*40,run_attempt=1,
                     status="completed",event="schedule",workflow_id=gate.SWE_ID,created_at=creation)
            return dict(row,**kw)
        anchor=event(anchor_id,409,"2026-11-29T20:00:00Z",conclusion="success")
        failed=event(100,410,"2026-12-04T10:00:00Z",conclusion="failure")
        published="c"*40
        names=("Verify SWE term and predecessor before publication",
               "Reconcile and publish Snow Pillow candidate onto current main",
               "Read back the published generation","Retain the verified generation for successor admission")
        def succeeded(names):
            return dict(conclusion="success",steps=[dict(name=n,number=i+1,status="completed",
                        conclusion="success") for i,n in enumerate(names)])
        raw=self.measured_exit()
        for stamp,expected in (("2026-12-04T11:00:00Z",True),("2026-12-05T11:00:00Z",False)):
            failed["event"]="schedule"
            current=event(112,411,stamp,status="in_progress")
            def get(path):
                if path.startswith("actions/workflows/"):
                    return dict(total_count=3,workflow_runs=[current,failed,anchor])
                if path == "actions/runs/100/artifacts?per_page=100":
                    return dict(total_count=1,artifacts=[self.artifact(raw)])
                self.fail(path)
            with (
                patch.dict(os.environ,SWE_CLEARANCE="fixture"),
                patch.object(gate,"git",return_value=""),
                patch.object(gate,"product_commit",return_value=published),
                patch.object(gate,"completed_jobs",side_effect=[
                    (prep,pub),(succeeded(gate.CANDIDATE_STEPS),succeeded(names))]),
                patch.object(gate,"generation_label",return_value=published),
                patch.object(gate,"artifact_bytes",return_value=raw)
            ):
                self.assertEqual(gate.standing_generation("a"*40,published,anchor_id,date(2026,12,1),
                                 current,get,"start"),(published,expected))

            # The same authenticated ledger also consumes the day under checkpoint
            # authority when the operator used the manual button.
            for row in (current,failed,anchor):
                row.update(path=gate.WORKFLOW, repository=dict(id=gate.REPO_ID),
                           head_repository=dict(id=gate.REPO_ID))
            failed["event"]="workflow_dispatch"
            with (patch.dict(os.environ,SWE_CLEARANCE=f"standing/2026-12-01/{'a'*40}/{published}/after-{anchor_id}"),
                  patch.object(gate,"git",return_value=""), patch.object(gate,"product_commit",return_value=published),
                  patch.object(gate,"completed_jobs",return_value=(prep,pub)),
                  patch.object(gate,"artifact_bytes",return_value=raw)):
                self.assertEqual(gate.standing_generation("a"*40,published,anchor_id,date(2026,12,1),
                                 current,get,"start"),(published,expected))
                with patch.object(gate,"artifact_bytes",return_value=raw+b"changed"), self.assertRaisesRegex(ValueError,"digest"):
                    gate.standing_generation("a"*40,published,anchor_id,date(2026,12,1),current,get,"start")


class NativeHTTP(unittest.TestCase):
    def test_curl_transport(self):
        seen = []

        class Fixture(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                seen.append(self.path)
                codes = {"/error": 500, "/redirect": 302, "/backoff": 503}
                self.send_response(codes.get(self.path, 200))
                body = b"[]"
                if self.path == "/redirect":
                    self.send_header("Location", "/unexpected")
                if self.path == "/backoff":
                    self.send_header("Retry-After", "600")
                if self.path in {"/large", "/chunked"}:
                    body = b"x"*(4*1024*1024+1)
                if self.path == "/chunked":
                    self.send_header("Transfer-Encoding", "chunked")
                    body = f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n"
                else:
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                subprocess.run(["Rscript", "--vanilla", "tests/test_snow_pillow_daily_http.R",
                                f"http://127.0.0.1:{server.server_port}"], cwd=ROOT, check=True)
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual(seen, ["/ok", "/error", "/redirect", "/backoff", "/large", "/chunked"])


if __name__ == "__main__":
    unittest.main()
