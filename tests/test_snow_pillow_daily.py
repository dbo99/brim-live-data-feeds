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
        self.env = dict(SWE_CLEARANCE="slots-v1/2026-11-26/" + "a"*40 + "/" + "b"*40 + "/after-123",
                        GITHUB_EVENT_NAME="schedule", SWE_CRON=gate.AM_CRON,
                        GITHUB_REPOSITORY="dbo99/brim-live-data-feeds", GITHUB_REF="refs/heads/main",
                        GITHUB_WORKFLOW_REF=f"dbo99/brim-live-data-feeds/{gate.WORKFLOW}@refs/heads/main",
                        GITHUB_RETENTION_DAYS="35", NRCS_HOLD="false", GITHUB_RUN_ATTEMPT="1")
        self.created = datetime(2026, 11, 27, 3, 30, tzinfo=timezone.utc)

    def test_delayed_event_uses_pacific_day(self):
        result = gate.slot(self.env, self.created, self.created)
        self.assertEqual(result[-1].key, "2026-11-26-AM")

    def test_standing_day_84_delayed_duplicate_cron_and_water_year(self):
        env = dict(self.env, SWE_CRON=gate.AM_CRON)
        later = self.created + timedelta(days=83)
        day = gate.slot(env, later, later)[-1]
        self.assertEqual(day.day, later.astimezone(gate.PACIFIC).date())
        with self.assertRaisesRegex(ValueError, "headroom"):
            gate.require_headroom(day, "acquire", day.release - timedelta(minutes=50))
        with self.assertRaisesRegex(ValueError, "Outside"):
            gate.slot(env, later.replace(year=2028), later.replace(year=2028))

    def test_overnight_no_work_and_successor_history(self):
        from cdec_live_jobs import SWE_BEFORE_BUILD
        # Synthetic ids. The two arrivals share yesterday's PM even after midnight.
        head, prior = "a"*40, "b"*40
        base = f"slots-v1/2026-12-24/{head}/{prior}/after-1"
        current = dict(id=1, run_number=1, run_attempt=1, head_sha=head, head_branch="main",
                       event="schedule", workflow_id=gate.SWE_ID, path=gate.WORKFLOW,
                       repository=dict(id=gate.REPO_ID), head_repository=dict(id=gate.REPO_ID),
                       created_at="2026-12-23T15:07:00Z", updated_at="2026-12-23T15:08:00Z",
                       status="completed", conclusion="success")
        history = [current]
        workflow = f"actions/workflows/{gate.SWE_ID}"
        api = {workflow: dict(state="active")}
        def source(command, *args):
            if command in ("fetch", "diff", "merge-base"):
                return ""
            if command == "rev-parse":
                return head
            self.assertEqual(command, "log")
            return prior

        def arrive(stamp, cron, expected, *, first=base, checked=None, phase="start", **extra):
            key = len(history) + 1
            bot = dict(type="Bot", id=gate.TRIGGER_ACTOR)
            row = dict(current, id=key, run_number=key, status="in_progress", conclusion=None,
                       event="schedule" if cron else "workflow_dispatch", created_at=stamp,
                       run_started_at=stamp, actor=bot if extra.get("SWE_SLOT") else dict(type="User"))
            api[f"actions/runs/{key}"] = row
            api[workflow + "/runs?per_page=100"] = dict(total_count=key, workflow_runs=[row, *history])
            with tempfile.TemporaryDirectory() as tmp:
                output, summary = Path(tmp)/"runner.out", Path(tmp)/"summary"
                env = dict(self.env, SWE_CLEARANCE=first, GITHUB_EVENT_NAME=row["event"], SWE_CRON=cron,
                           GITHUB_RUN_ID=str(key), GITHUB_SHA=head, GITHUB_OUTPUT=str(output),
                           GITHUB_STEP_SUMMARY=str(summary), **extra)
                with (patch.dict(os.environ, env, clear=True), patch.object(gate, "github", api.__getitem__),
                      patch.object(gate, "git", source), patch.object(gate, "Path") as fixture,
                      patch.object(gate, "GitRecord") as store, patch.object(gate, "datetime", wraps=datetime) as clock):
                    fixture.return_value.read_text.return_value = json.dumps(
                        dict(current_water_year=2027, fetch_end_date="2026-12-22"))
                    clock.now.return_value = gate.created_at(dict(row, created_at=checked or stamp))
                    try:
                        gate.main(phase)
                    finally:
                        store.assert_not_called()
                        if expected is None:
                            self.assertFalse(output.exists() or summary.exists())
                self.assertEqual(output.read_text(), "decision=" + expected + "\n")
                text = summary.read_text()
                self.assertIn("Created " + stamp, text)
                self.assertIn("Run started " + stamp, text)
                self.assertIn("Checked " + (checked or stamp), text)
                self.assertEqual("No new delivery" in text, expected != "acquire")
                return row, text

        pm, late, am = "2026-12-24T07:07:00Z", "2026-12-24T14:46:27Z", "2026-12-24T15:07:00Z"
        slot = "2026-12-23-PM"
        app, text = arrive(pm, "", "not_yet_active", SWE_SLOT=slot, checked="2026-12-24T08:01:00Z")
        self.assertIn("Trigger-app dispatch", text)
        self.assertIn(slot, text)
        self.assertIn("Query cutoff 2026-12-23", text)
        self.assertIn("No acquisition attempted. Publication skipped.", text)
        for phase in ("acquire", "publish"):
            with self.assertRaisesRegex(ValueError, "not_yet_active"):
                arrive(pm, gate.PM_CRON, None, phase=phase)
        for invalid in ("", base.replace("2026-12-24", "20261224"), base.replace("2026-", "2027-")):
            with self.assertRaises(ValueError):
                arrive(pm, gate.PM_CRON, None, first=invalid)
        with self.assertRaisesRegex(ValueError, "Uncleared"):
            arrive(pm, gate.PM_CRON, None, NRCS_HOLD="true")
        with patch.dict(api[workflow], state="disabled_manually"), self.assertRaisesRegex(ValueError, "revoked"):
            arrive(late, gate.PM_CRON, None)
        with self.assertRaisesRegex(ValueError, "Unbound SWE App"):
            arrive(pm, "", None, SWE_SLOT="2026-12-24-AM")

        def finish(row):
            history.insert(0, dict(row, status="completed", conclusion="success"))
            key = row["id"]
            names = SWE_BEFORE_BUILD + gate.CANDIDATE_STEPS
            steps = [dict(number=i, status="completed", name=name, conclusion="success" if i <= 3 else "skipped")
                     for i, name in enumerate(names, 1)]
            prep = dict(id=2*key, run_id=key, run_attempt=1, head_sha=head, name="prepare-candidate",
                        status="completed", conclusion="success", steps=steps)
            pub = dict(prep, id=2*key+1, name="publish-to-main", conclusion="skipped", steps=[])
            api[f"actions/runs/{key}/jobs?filter=all&per_page=100"] = dict(total_count=2, jobs=[prep, pub])
            api[f"actions/runs/{key}/artifacts?per_page=100"] = dict(total_count=0, artifacts=[])
            return prep

        finish(app)
        native, text = arrive(late, gate.PM_CRON, "not_yet_active")
        self.assertIn("Native schedule", text)
        self.assertIn(gate.PM_CRON, text)
        self.assertIn(slot, text)
        active = base.replace("2026-12-24", "2026-12-23")
        # With an earlier authority the same 06:46 arrival misses the start reserve.
        history[-1]["created_at"] = history[-1]["updated_at"] = "2026-12-22T15:07:00Z"
        _, text = arrive(late, gate.PM_CRON, "too_late", first=active)
        self.assertIn("Missed the start window", text)
        for phase, edge in (("acquire", "2026-12-24T14:17:00Z"), ("publish", "2026-12-24T14:47:00Z")):
            with self.assertRaisesRegex(ValueError, phase + " headroom"):
                arrive(pm, gate.PM_CRON, None, first=active, phase=phase, checked=edge)
        history[-1]["created_at"] = history[-1]["updated_at"] = "2026-12-23T15:07:00Z"
        prep = finish(native)
        _, text = arrive(am, "", "acquire")
        self.assertIn("Manual dispatch", text)
        self.assertIn("2026-12-24-AM", text)
        self.assertIn("Query cutoff 2026-12-23", text)
        self.assertIn("pending", text)
        with patch.dict(prep, conclusion="failure"), patch.dict(history[0], conclusion="failure"):
            arrive(am, gate.AM_CRON, "acquire")  # Older failed checks remain recognizable.
        with patch.dict(prep["steps"][-3], status="in_progress"), self.assertRaisesRegex(ValueError, "terminal"):
            arrive(am, gate.AM_CRON, None)
        with patch.dict(api["actions/runs/3/artifacts?per_page=100"], total_count=1, artifacts=[dict(id=7)]), \
                self.assertRaisesRegex(ValueError, "Conflicting evidence"):
            arrive(am, gate.AM_CRON, None)
        with patch.dict(history[0], run_attempt=2), self.assertRaisesRegex(ValueError, "Unreconciled"):
            arrive(am, gate.AM_CRON, None)

    def test_manual_button_and_crons_share_one_standing_slot(self):
        expected = gate.slot(self.env, self.created, self.created)
        for event, cron in (("workflow_dispatch", ""), ("schedule", gate.AM_CRON)):
            env = dict(self.env, GITHUB_EVENT_NAME=event, SWE_CRON=cron)
            self.assertEqual(gate.slot(env, self.created, self.created, {"type": "User"}), expected)
            for overrides in (dict(NRCS_HOLD="true"), dict(GITHUB_RUN_ATTEMPT="2"), dict(SWE_CLEARANCE="")):
                with self.assertRaises(ValueError):
                    gate.slot(dict(env, **overrides), self.created, self.created)

    def test_app_intent_cannot_cross_openings_or_be_supplied_by_operator(self):
        bot = {"type":"Bot", "id":gate.TRIGGER_ACTOR}
        env = dict(self.env, GITHUB_EVENT_NAME="workflow_dispatch", SWE_SLOT="2026-11-26-AM")
        self.assertEqual(gate.slot(env, self.created, self.created, bot)[-1].key, env["SWE_SLOT"])
        for actor, key in ((bot, ""), (bot, "2026-11-26-PM"), (bot, "2026-11-25-AM"),
                           (dict(bot,id=30),env["SWE_SLOT"]), ({"type":"User"},env["SWE_SLOT"])):
            with self.assertRaises(ValueError):
                gate.slot(dict(env,SWE_SLOT=key), self.created, self.created, actor)
        with self.assertRaises(ValueError):
            gate.slot(dict(self.env,SWE_CLEARANCE=self.env["SWE_CLEARANCE"].replace("slots-v1/", "standing/")),
                      self.created, self.created)

    def test_dst_pm_length_and_absolute_reserves(self):
        for stamp, hours in (("2027-03-14T07:07Z",7), ("2027-11-07T06:07Z",9),
                             ("2026-12-18T07:07Z",8), ("2027-03-14T14:07Z",16)):
            start = datetime.fromisoformat(stamp.replace("Z","+00:00"))
            win = gate.opportunity(start)
            self.assertEqual(win.release-start,timedelta(hours=hours))
            self.assertEqual(gate.opportunity(win.release-timedelta(seconds=1)),win)
            self.assertNotEqual(gate.opportunity(win.release),win)
            for phase, minutes in (("start",80), ("acquire",50), ("publish",20)):
                edge = win.release-timedelta(minutes=minutes)
                with self.assertRaises(ValueError): gate.require_headroom(win,phase,edge)
                gate.require_headroom(win,phase,edge-timedelta(seconds=1))

    def test_blocked_cdec_before_manual_acquisition(self):
        from cdec_backoff import Hold, ORIGIN
        source = "a"*40
        policy = f"slots-v1/2026-11-26/{source}/{'b'*40}/after-123"
        owner = dict(feed="reservoir",run=7,attempt=1,job=8,source=source)
        current = dict(id=9,actor=dict(type="User"),workflow_id=gate.SWE_ID,head_sha=source,head_branch="main",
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
        env = self.env
        for stamp in ("2026-12-04T11:06:38+00:00", "2026-12-04T11:41:18+00:00",
                      "2026-12-04T08:00:00+00:00"):
            created = datetime.fromisoformat(stamp)
            day = gate.slot(env, created, created)[-1]
            self.assertEqual(day.key, "2026-12-03-PM")
            self.assertEqual(gate.fetch_cutoff(created), date(2026, 12, 3))
            with self.assertRaisesRegex(ValueError, "publish headroom"):
                gate.require_headroom(day, "publish", created.replace(day=5, hour=22))
        nominal = created.replace(day=5, hour=7, minute=7)
        self.assertEqual(gate.fetch_cutoff(nominal), date(2026, 12, 4))

    def test_reject_retired_authority_and_preserve_receipt_retention(self):
        env = self.env
        late = self.created
        standing = env["SWE_CLEARANCE"]
        for raw in (standing.replace("slots-v1/2026-11-26", "schedule/2026-11-26/2026-11-30").replace("after-", ""),
                    standing.replace("after-", ""), standing + ";archive406=" + "1"*64,
                    standing + ";anchor_policy=" + "2"*64):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                gate.slot(dict(env, SWE_CLEARANCE=raw), late, late)
        for short in ("", "34", "unknown"):
            with self.assertRaisesRegex(ValueError, "retention"):
                gate.slot(dict(env, GITHUB_RETENTION_DAYS=short), late, late)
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

    def test_early_manual_creation_and_water_year_barrier(self):
        for stamp in ("2027-03-14T10:00:00+00:00", "2027-06-05T09:00:00+00:00"):
            created = datetime.fromisoformat(stamp)
            env = dict(self.env, GITHUB_EVENT_NAME="workflow_dispatch")
            window = gate.slot(env, created, created, {"type":"User"})[-1]
            self.assertEqual(window.day, created.date()-timedelta(days=1))
            self.assertEqual(gate.fetch_cutoff(created), window.day)
        with self.assertRaisesRegex(ValueError, "publish headroom"):
            gate.require_headroom(gate.Opportunity(date(2027, 9, 30),"PM"), "publish",
                                  datetime(2027, 10, 1, 7, tzinfo=timezone.utc))

    def test_headroom_and_stale_day(self):
        release = self.created.replace(hour=7, minute=7)
        day = gate.slot(self.env, self.created, self.created)[-1]
        for phase, minutes in (("start", 80), ("acquire", 50), ("publish", 20)):
            boundary = release - timedelta(minutes=minutes)
            gate.require_headroom(day, phase, boundary - timedelta(seconds=1))
            with self.subTest(phase=phase), self.assertRaisesRegex(ValueError, phase + " headroom"):
                gate.require_headroom(day, phase, boundary)
        with self.assertRaisesRegex(ValueError, "acquire headroom"):
            gate.require_headroom(day, "acquire", release + timedelta(hours=17))

    def test_readback_reports_only_verified_provider_actions(self):
        old, new = "a"*40, "b"*40
        actions = dict(nrcs_snotel=dict(publication_action="refreshed", included_state=dict(observation_date="2026-12-23")),
                       cdec_snow_sensor=dict(publication_action="carried_forward", included_state=dict(observation_date="2026-12-12")))
        with patch.object(gate, "report") as log, patch.object(gate, "git") as local:
            gate.report_readback(old, old, None)
            self.assertIn("No new delivery", log.call_args.args[0])
            gate.report_readback(old, new, False)
            self.assertIn("not independently established", log.call_args.args[0])
            local.assert_not_called()
            local.return_value = json.dumps(dict(provider_state=dict(providers=actions)))
            gate.report_readback(old, new, True)
            local.assert_called_once_with("show", new + ":docs/data/snow_pillow_release.json")
            text = log.call_args.args[0]
            self.assertIn("SNOTEL-SWE refreshed (2026-12-23)", text)
            self.assertIn("CDEC-SWE carried_forward (2026-12-12)", text)

    def test_expiry_identity_and_holds(self):
        for key, value in dict(SWE_CLEARANCE="", SWE_CRON="other", NRCS_HOLD="true",
                               GITHUB_RUN_ATTEMPT="2", GITHUB_EVENT_NAME="push",
                               GITHUB_REF="refs/heads/other").items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                gate.slot({**self.env, key: value}, self.created, self.created)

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


class ActiveInventory(unittest.TestCase):
    def setUp(self):
        self.current = dict(id=13, head_sha="a"*40, run_attempt=1)
        self.now = datetime(2026, 12, 15, 22, 25, tzinfo=timezone.utc)
        self.day = gate.opportunity(self.now)
        self.prep = dict(id=14, run_id=13, head_sha="a"*40, run_attempt=1,
                         name="prepare-candidate", status="in_progress", started_at=self.now.isoformat())
        self.prefix = f"actions/workflows/{gate.SWE_ID}/runs?per_page=100&status="
        self.run = dict(self.current, workflow_id=gate.SWE_ID, status="queued")
        self.reads = []
        self.empty = dict(total_count=0, workflow_runs=[])
        self.bad = dict(total_count=1, workflow_runs=[])

    def check(self, *pages):
        self.reads.clear()

        def get(path):
            self.reads.append(path)
            if path == "actions/runs/13/jobs?filter=all&per_page=100":
                return dict(total_count=1, jobs=[self.prep])
            if path == self.prefix + "queued":
                return pages[self.reads.count(path) - 1]
            if path == self.prefix + "in_progress" and len(pages) == 3:
                return pages[2]
            return self.empty

        with patch.object(gate, "datetime", wraps=datetime) as clock, patch.object(gate, "sleep"):
            clock.now.return_value = self.now
            gate.check_shared_activity(self.current, get, None, self.day)

    def test_one_fresh_sweep_after_moving_inventory(self):
        self.check(self.empty)
        baseline = self.reads.copy()
        self.assertEqual(len(baseline), 20)
        one = dict(total_count=1, workflow_runs=[self.run])
        moving = dict(total_count=1, workflow_runs=[dict(self.run, status="in_progress")])
        for pages in [(self.bad, self.empty), (dict(total_count=2, workflow_runs=[self.run]*2), one),
                      (one, self.empty, moving), (moving, one)]:
            with self.subTest(first=pages[0]):
                self.check(*pages)
                self.assertEqual(self.reads[-20:], baseline)
                self.assertEqual(self.reads.count(baseline[0]), 2)

    def test_persistent_mismatch_and_fixed_limits(self):
        with self.assertRaisesRegex(ValueError, "workflow=288862661 status=queued returned=0 unique=0 expected=1"):
            self.check(self.bad, self.bad)
        self.assertEqual(self.reads.count(self.prefix + "queued"), 2)
        with self.assertRaisesRegex(ValueError, "excessive"):
            self.check(dict(total_count=101, workflow_runs=[]))
        self.assertEqual(self.reads.count(self.prefix + "queued"), 1)
        for offset, reason in ((timedelta(minutes=30), "preparation"), (timedelta(), "acquire")):
            self.prep["started_at"] = (self.now - offset).isoformat()
            if not offset:
                self.now += timedelta(hours=23, minutes=4, seconds=30)
            with self.assertRaisesRegex(ValueError, reason):
                self.check(self.bad)

    def test_no_refresh_for_conflict_or_read_refusal(self):
        for count in (1, 2):
            peer = dict(self.run, id=22, status="in_progress")
            job = dict(self.prep, run_id=22)
            def get(path):
                if "/jobs?" in path:
                    self.assertIn("runs/22/", path)
                    return dict(total_count=1, jobs=[job])
                if path == self.prefix + "in_progress":
                    return dict(total_count=count, workflow_runs=[peer])
                return self.empty
            with self.assertRaisesRegex(ValueError, "Competing"):
                gate.check_shared_activity(self.current, get, None, self.day)
        for error in (subprocess.CalledProcessError(1, "gh"), subprocess.TimeoutExpired("gh", 15)):
            with patch.object(gate, "github", side_effect=error) as get:
                with self.assertRaises(type(error)):
                    gate.check_shared_activity(self.current, get, None, self.day)
                get.assert_called_once()

    def test_peer_reads_are_bounded_and_no_history_retry(self):
        peers = [dict(self.run, id=i, status="in_progress") for i in range(20, 31)]

        def get(path):
            self.reads.append(path)
            if "/jobs?" in path:
                job = dict(self.prep, run_id=int(path.split("/")[2]), status="completed", conclusion="success")
                return dict(total_count=1, jobs=[job])
            if path == self.prefix + "in_progress":
                return dict(total_count=len(peers), workflow_runs=peers)
            return self.empty

        with self.assertRaisesRegex(ValueError, "Shared inventory read limit"):
            gate.check_shared_activity(self.current, get, None, self.day)
        self.assertEqual(sum("/jobs?" in p for p in self.reads), 10)
        with self.assertRaisesRegex(ValueError, "Incomplete GitHub inventory") as failure:
            gate.complete(dict(total_count=1, artifacts=[]), "artifacts")
        self.assertNotIsInstance(failure.exception, gate.MovingInventory)

    def test_refresh_deadline_covers_job_read_and_restores_handler(self):
        previous = gate.signal.getsignal(gate.signal.SIGALRM)
        def get(path):
            if "/jobs?" in path:
                gate.signal.raise_signal(gate.signal.SIGALRM)
            return self.bad
        with patch.object(gate, "datetime", wraps=datetime) as clock:
            clock.now.return_value = self.now
            with self.assertRaisesRegex(TimeoutError, "refresh expired"):
                gate.check_shared_activity(self.current, get, None, self.day)
        self.assertEqual(gate.signal.getsignal(gate.signal.SIGALRM), previous)
        self.assertEqual(gate.signal.alarm(0), 0)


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
        self.current = dict(id=57, actor={"type":"User"}, run_number=409, run_attempt=1, head_sha=self.anchor,
                          head_branch="main", event="schedule", workflow_id=gate.SWE_ID,
                          created_at="2026-11-28T02:00:00Z", status="in_progress", path=gate.WORKFLOW,
                          repository=dict(id=gate.REPO_ID), head_repository=dict(id=gate.REPO_ID))
        self.prior = dict(self.current, id=32, run_number=408, status="completed", conclusion="success",
                        created_at="2026-11-27T01:00:00Z")
        self.anchor_run = dict(self.prior, id=31, run_number=407, created_at="2026-11-25T22:20:00Z",
                               updated_at="2026-11-25T22:30:00Z")
        self.prep = dict(id=11, run_id=32, head_sha=self.anchor, run_attempt=1, status="completed",
                       name="prepare-candidate", conclusion="success",
                       steps=[dict(name=gate.BUILD, conclusion="success")])
        self.pub = dict(self.prep, id=12, name="publish-to-main", steps=[])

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
        clearance = f"slots-v1/2026-11-01/{self.anchor}/{self.anchor}/after-1"
        prior = dict(self.prior, run_number=550, created_at="2027-01-12T23:21:00Z")
        failed = dict(prior, id=54, run_number=551, conclusion="failure", created_at="2027-01-13T00:30:00Z")
        current = dict(self.current, run_number=552, created_at="2027-01-13T01:00:00Z")
        names = [gate.BUILD, "Validate and describe Snow Pillow candidate artifact",
                 "Upload validated Snow Pillow publication candidate"]
        digest = hashlib.sha256(clearance.encode()).hexdigest()
        pub_names = ["Verify SWE term and predecessor before publication",
                     "Reconcile and publish Snow Pillow candidate onto current main",
                     "Read back the published generation", "Retain SWE generation "+self.anchor+"-"+digest+"-2027-01-12-AM"]
        def steps(names, outcome):
            return [dict(name=n, conclusion=outcome, status="completed", number=i+1) for i,n in enumerate(names)]
        self.prep["steps"] = steps(names, "success")
        self.prep["steps"][0].update(started_at=prior["created_at"], completed_at="2027-01-12T23:30:00Z")
        self.pub["steps"] = steps(pub_names, "success")
        stopped = dict(self.prep, id=60, run_id=54, conclusion="failure", steps=steps(names, "skipped"))
        skipped = dict(self.pub, id=61, run_id=54, conclusion="skipped", steps=[])
        artifacts = []
        history = [current, failed, prior]
        # The API serves at most 100 recent rows. The bootstrap run is hundreds
        # of runs back and would refuse if requested.
        # An earlier delivery before the physical-date boundary anchors the debit scan.
        earlier = dict(prior, id=699, run_number=549, created_at="2027-01-11T22:15:00Z")
        history.append(earlier)
        history.extend(dict(prior,id=700+i,run_number=548-i) for i in range(96))
        def get(path):
            if path.endswith("/runs?per_page=100"):
                return dict(total_count=552, workflow_runs=history)
            if path.endswith("/54/jobs?filter=all&per_page=100"):
                return dict(total_count=2, jobs=[stopped, skipped])
            if path.endswith("/32/jobs?filter=all&per_page=100"):
                return dict(total_count=2, jobs=[self.prep,self.pub])
            if path.endswith("/54/artifacts?per_page=100"):
                return dict(total_count=len(artifacts), artifacts=artifacts)
            if path.endswith("/699/jobs?filter=all&per_page=100"):
                previous = steps(names, "success")
                previous[0].update(started_at=earlier["created_at"], completed_at="2027-01-11T22:25:00Z")
                marks = steps([n.replace("01-12-AM","01-11-AM") for n in pub_names],"success")
                return dict(total_count=2,jobs=[dict(self.prep,run_id=699,id=28,steps=previous),
                                                dict(self.pub,run_id=699,id=29,steps=marks)])
            self.fail("Unexpected historical read "+path)
        def admit(phase="start"):
            with patch.dict(os.environ, SWE_CLEARANCE=clearance):
                return gate.standing_generation(self.anchor,self.anchor,1,date(2026,11,1),current,get,phase)
        self.assertEqual(admit(), (self.anchor, "slot_spent"))
        with patch.dict(current,created_at="2027-01-16T01:00:00Z"):
            self.assertEqual(admit(), (self.anchor, None))
        with patch.dict(failed,conclusion="success"), patch.dict(stopped,conclusion="success"):
            self.assertEqual(admit(), (self.anchor, "slot_spent"))
            with patch.dict(current,created_at="2027-01-16T01:00:00Z"):
                self.assertEqual(admit(), (self.anchor, None))
        for change in ({"conclusion":"success"},{"conclusion":"cancelled"}):
            with patch.dict(stopped["steps"][0],change), self.assertRaisesRegex(ValueError,"spending"):
                admit()
        with patch.dict(stopped["steps"][0],status="in_progress"), self.assertRaisesRegex(ValueError,"terminal steps"):
            admit()
        artifacts.append({"id":92})
        with self.assertRaisesRegex(ValueError, "Conflicting evidence"):
            admit()
        artifacts.clear()
        with patch.dict(self.pub["steps"][2],conclusion="skipped"), self.assertRaisesRegex(ValueError,"readback"):
            admit()
        with patch.dict(failed, created_at="2027-01-14T01:00:00Z"), self.assertRaisesRegex(ValueError, "Unreconciled standing history"):
            admit()
        history[-1] = dict(current, id=11000, run_number=553, status="completed")
        with self.assertRaisesRegex(ValueError, "superseded"): admit()

    def test_settled_events_share_day_and_authenticate_publisher_readback(self):
        import hashlib
        policy = f"slots-v1/2026-11-26/{self.anchor}/{self.anchor}/after-31"
        identity = dict(path=gate.WORKFLOW, repository=dict(id=gate.REPO_ID),
                        head_repository=dict(id=gate.REPO_ID))
        current = dict(self.current, **identity, created_at="2026-11-27T02:00:00Z")
        prior = dict(self.prior, **identity)
        boundary = dict(self.anchor_run, **identity)
        marker = "Retain SWE generation " + self.anchor + "-" + hashlib.sha256(policy.encode()).hexdigest()+"-2026-11-26-AM"
        def steps(names):
            return [dict(number=i, status="completed", name=n, conclusion="success")
                    for i, n in enumerate(names, 1)]
        self.prep["steps"] = steps(gate.CANDIDATE_STEPS)
        self.prep["steps"][0].update(started_at=prior["created_at"], completed_at="2026-11-27T01:10:00Z")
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
            self.assertEqual(admit(), (self.anchor, "slot_spent"))
            with patch.dict(current, created_at="2026-11-28T02:00:00Z"):
                self.assertEqual(admit(), (self.anchor, None))
        with patch.dict(self.pub["steps"][-1], name=marker[:-1]), self.assertRaisesRegex(ValueError, "readback"):
            admit()
        for field in (dict(status="in_progress"), dict(run_attempt=2), dict(path="other"),
                      dict(head_repository=dict(id=42)), dict(conclusion="cancelled")):
            with patch.dict(prior, field), self.assertRaises(ValueError):
                admit()
        pending = dict(current, id=99, run_number=current["run_number"]+1, status="queued")
        rows.insert(0, pending)
        with patch.object(gate, "queued_under_lock", return_value=True):
            self.assertEqual(admit(), (self.anchor, "slot_spent"))
            with patch.dict(pending, status="in_progress"):
                waiting_status = "pending"
                self.assertEqual(admit(), (self.anchor, "slot_spent"))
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

    def test_midnight_build_and_morning_debit_survive_latest_noop(self):
        import hashlib
        policy = f"slots-v1/2026-11-26/{self.anchor}/{self.anchor}/after-31"
        digest = hashlib.sha256(policy.encode()).hexdigest()
        # The previous PM ran across midnight. AM rechecked the same
        # cutoff. A third physical start that evening would exceed the cap.
        pm = dict(self.prior, created_at="2026-11-27T07:10:00Z")
        am = dict(pm, id=33, run_number=409, event="workflow_dispatch", created_at="2026-11-27T15:07:00Z")
        current = dict(self.current, run_number=410, created_at="2026-11-28T07:07:00Z")
        records = [current, am, pm, self.anchor_run]
        def steps(names):
            return [dict(name=n, number=i, status="completed", conclusion="success")
                    for i,n in enumerate(names, 1)]
        def make_jobs(row, start, end):
            window = gate.opportunity(gate.created_at(row))
            build = steps(gate.CANDIDATE_STEPS)
            build[0].update(started_at=start, completed_at=end)
            names = ["Verify SWE term and predecessor before publication",
                     "Reconcile and publish Snow Pillow candidate onto current main",
                     "Read back the published generation", f"Retain SWE generation {self.anchor}-{digest}-{window.key}"]
            return [dict(self.prep, id=row["id"]*2, run_id=row["id"], steps=build),
                    dict(self.pub, id=row["id"]*2+1, run_id=row["id"], steps=steps(names))]
        jobs = {32: make_jobs(pm,"2026-11-27T07:58:00Z","2026-11-27T08:10:00Z"),
                33: make_jobs(am,"2026-11-27T15:22:00Z","2026-11-27T15:40:00Z")}
        def get(path):
            if path.startswith("actions/workflows/"):
                return dict(total_count=len(records),workflow_runs=records)
            return dict(total_count=2,jobs=jobs[int(path.split("/")[2])])
        def admit():
            with patch.dict(os.environ, SWE_CLEARANCE=policy):
                return gate.standing_generation(self.anchor,self.anchor,31,date(2026,11,26),current,get,"acquire")
        self.assertEqual(admit(),(self.anchor,"physical_limit"))
        with patch.dict(current,created_at="2026-11-28T08:01:00Z"):
            self.assertEqual(admit(),(self.anchor,None))
        with patch.dict(jobs[32][0]["steps"][0],completed_at="2026-11-27T07:59:00Z"):
            self.assertEqual(admit(),(self.anchor,None))
        with patch.dict(jobs[32][0]["steps"][0],completed_at=None), self.assertRaisesRegex(ValueError,"spending"):
            admit()
        with patch.dict(jobs[33][1]["steps"][-1],name="wrong slot"), self.assertRaisesRegex(ValueError,"readback"):
            admit()
        with patch.dict(pm,created_at=am["created_at"]), self.assertRaisesRegex(ValueError,"Duplicate SWE slot"):
            admit()

    def transition_history(self):
        # A future-start settlement after a failed preflight. The midnight
        # event behind it belongs to yesterday's PM. Today's suffix runs on
        # intervening source. All commits are confined to the fixture repo.
        path = Path("scripts/snow_pillow_daily_gate.py")
        path.parent.mkdir(exist_ok=True)
        path.write_text("second fixture release")
        gate.git("add", str(path))
        gate.git("commit", "-qm", "Settled future start")
        incumbent = gate.git("rev-parse", "HEAD")
        rows, api = [], {}
        for n, stamp in enumerate(("2026-11-25T22:20:00Z", "2026-11-27T07:55:00Z",
                                   "2026-11-27T15:09:00Z", "2026-11-27T16:00:00Z"), 30):
            sha = incumbent if n == 33 else self.anchor
            row = dict(self.prior, id=n, run_number=n, head_sha=sha, created_at=stamp,
                       updated_at=stamp.replace(":00Z", ":30Z"), conclusion="failure")
            rows.insert(0, row)
            steps = [dict(name=name, status="completed", conclusion="skipped", number=i)
                     for i, name in enumerate(gate.CANDIDATE_STEPS, 1)]
            prep = dict(self.prep, id=n*2, head_sha=sha, run_id=n, conclusion="failure", steps=steps)
            pub = dict(self.pub, id=n*2+1, head_sha=sha, run_id=n, conclusion="skipped", steps=[])
            api[f"actions/runs/{n}/jobs?filter=all&per_page=100"] = dict(total_count=2, jobs=[prep, pub])
            api[f"actions/runs/{n}/artifacts?per_page=100"] = dict(total_count=0, artifacts=[])
        path.write_text("third fixture release")
        gate.git("commit", "-qam", "Successor")
        source = gate.git("rev-parse", "HEAD")
        self.first = date(2026, 11, 27)
        self.before = datetime.fromisoformat("2026-11-27T17:00:00+00:00")
        self.future = f"slots-v1/2026-11-28/{incumbent}/{self.anchor}/after-32"
        self.rows, self.api, self.source = rows, api, source
        self.policy = f"slots-v1/{self.first}/{source}/{self.anchor}/after-33/" + self.proof()

    def proof(self):
        return gate.zero_binding(self.rows, self.first, self.anchor, self.future.split("/")[2],
                                 self.api.__getitem__, self.before, incumbent=self.future)

    def successor(self, stamp="2026-11-27T18:00:00Z", *, policy=None, head=None):
        current = dict(self.current, head_sha=head or self.source, created_at=stamp,
                       run_number=self.rows[0]["run_number"]+1)
        page = dict(total_count=len(self.rows)+1, workflow_runs=[current, *self.rows])
        self.api[f"actions/workflows/{gate.SWE_ID}/runs?per_page=100"] = page
        policy = policy or self.policy
        fields = gate.checkpoint_fields(policy)
        with patch.dict(os.environ, SWE_CLEARANCE=policy):
            return gate.standing_generation(fields[1], fields[2], fields[3], fields[0],
                                            current, self.api.__getitem__, "start")

    def test_fenced_zero_checkpoint_to_manual_bot_and_native(self):
        self.transition_history()
        workflow = f"actions/workflows/{gate.SWE_ID}"
        live = self.rows[0]["head_sha"]
        config = dict(ruleset_id=1, ruleset_updated_at="fixture", accepted_proof_workflow=1,
                      accepted_proof_run=2, accepted_proof_source=live, root="c"*40)
        api = dict(self.api)
        api.update({workflow: dict(state="disabled_manually"),
                    workflow+"/runs?per_page=1": dict(workflow_runs=self.rows[:1]),
                    workflow+"/runs?per_page=100": dict(total_count=len(self.rows), workflow_runs=self.rows),
                    "git/ref/heads/main": dict(object=dict(sha=live)),
                    "actions/variables/SWE_PROVIDER_CLEARANCE": dict(value=self.future),
                    "actions/variables/SCAN_PROVIDER_HOLD": dict(value="false"),
                    "actions/variables/CDEC_LIVE_CONTROL": dict(value=json.dumps(config))})
        with (patch.dict(os.environ, clear=False), patch.object(gate, "GitRecord") as store,
              patch.object(gate, "datetime", wraps=datetime) as clock):
            store.return_value.read.return_value = (config["root"], gate.CLEAR)
            store.return_value.tip.return_value = config["root"]
            store.return_value.read_commit.return_value = (dict(parents=[]), gate.CLEAR)
            clock.now.side_effect = lambda zone: self.before.astimezone(zone)
            legacy = gate.review_checkpoint(api.__getitem__)
            self.assertEqual(legacy["earliest_first_day"], "2026-11-28")
            with patch.dict(api[workflow], state="active"), self.assertRaisesRegex(ValueError, "Fence"):
                gate.review_checkpoint(api.__getitem__, same_day=True)
            proposed = gate.review_checkpoint(api.__getitem__, same_day=True)
            self.assertEqual(proposed["earliest_first_day"], str(self.first))
            self.assertEqual(proposed["through_run"], 33)
            self.assertEqual(proposed["last_good"], self.anchor)
            self.assertEqual(proposed["zero_binding"], self.policy.split("/")[-1])
        for actor, app, event in (("User", "", "workflow_dispatch"), ("Bot", "2026-11-27-PM", "workflow_dispatch"),
                                  ("User", "", "schedule")):
            current = dict(self.current, head_sha=self.source, run_number=34, event=event,
                           actor=dict(type=actor, id=gate.TRIGGER_ACTOR if app else 1),
                           created_at="2026-11-28T07:08:00Z")
            self.entry_points(current, self.policy, self.rows, self.api, app)

    def test_zero_transition_covers_anchor_suffix_and_prior_pm(self):
        self.transition_history()
        self.assertEqual(self.successor(), (self.anchor, None))
        self.assertEqual(self.successor("2026-11-28T07:08:00Z"), (self.anchor, None))
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            self.successor(policy=self.policy.rsplit("/", 1)[0])
        for bad in ("", "zero-v1-true", "zero-v2-"+"0"*64, "zero-v1-"+"f"*63):
            with self.assertRaises(ValueError):
                gate.checkpoint_fields(self.policy.rsplit("/", 1)[0]+"/"+bad)
        with self.assertRaisesRegex(ValueError, "Changed SWE"):
            self.successor(policy=self.policy.rsplit("-", 1)[0]+"-"+"0"*64)
        with self.assertRaisesRegex(ValueError, "overlapping"):
            self.successor("2026-11-27T16:00:10Z")
        for n in (31, 32, 33):
            prep, pub = self.api[f"actions/runs/{n}/jobs?filter=all&per_page=100"]["jobs"]
            row = self.rows[33-n]
            # Failed reservation, component-only, failed publication or no-op:
            # the build itself charges even without reported provider bytes.
            for build, outcome in (("failure", "skipped"), ("success", "failure"), ("success", "success")):
                with (self.subTest(n=n, build=build, publisher=outcome),
                      patch.dict(prep["steps"][0], conclusion=build, started_at=row["created_at"],
                                 completed_at="2026-11-27T08:00:00Z" if n == 31 else row["updated_at"]),
                      patch.dict(pub, conclusion=outcome),
                      patch.dict(row, updated_at="2026-11-27T08:01:00Z" if n == 31 else row["updated_at"])):
                    for verify in (self.proof, self.successor):
                        with self.assertRaisesRegex(ValueError, "already charged"):
                            verify()
            with patch.dict(prep["steps"][0], conclusion="failure"), self.assertRaisesRegex(ValueError, "interval"):
                self.proof()

    def test_zero_transition_cannot_skip_a_gap_or_accept_moving_evidence(self):
        self.transition_history()
        for changes in (dict(status="queued"), dict(status="in_progress"), dict(run_attempt=2),
                        dict(run_number=29), dict(head_branch="other"), dict(repository={"id":0}),
                        dict(conclusion="cancelled"), dict(updated_at="2026-11-27T18:20:00Z")):
            with patch.dict(self.rows[2], changes), self.assertRaises(ValueError):
                self.successor()
        with patch.dict(self.rows[2], event="workflow_dispatch"), self.assertRaisesRegex(ValueError, "Changed"):
            self.successor()
        artifacts = self.api["actions/runs/31/artifacts?per_page=100"]
        with patch.dict(artifacts, total_count=1), self.assertRaisesRegex(ValueError, "inventory"):
            self.successor()
        with patch.dict(artifacts, total_count=1, artifacts=[dict(id=1, expired=True)]), self.assertRaises(ValueError):
            self.proof()
        jobs = self.api["actions/runs/32/jobs?filter=all&per_page=100"]["jobs"]
        with patch.dict(jobs[0], head_sha=self.source), self.assertRaisesRegex(ValueError, "mismatched"):
            self.proof()
        with patch.dict(jobs[0], id=1000), self.assertRaisesRegex(ValueError, "Changed"):
            self.successor()
        self.rows.insert(0, dict(self.rows[0], id=34, run_number=34))
        with self.assertRaisesRegex(ValueError, "Unreviewed"):
            self.successor()
        self.rows.pop(0)
        self.rows.pop()
        with self.assertRaisesRegex(ValueError, "interval"):
            self.successor()

    def test_zero_transition_rolls_after_delivery_but_never_reopens_a_debit(self):
        import hashlib
        self.transition_history()
        for name in (gate.PRODUCT[1], gate.PRODUCT[3]):
            Path(name).write_text(json.dumps({"current_water_year": 2027, "fetch_end_date": "2026-11-26"}))
        gate.git("commit", "-qam", "Update snow pillow SWE latest feed (run 34)")
        product = gate.git("rev-parse", "HEAD")
        am = dict(self.prior, id=34, head_sha=self.source, run_number=34, event="workflow_dispatch",
                  created_at="2026-11-27T17:10:00Z", updated_at="2026-11-27T17:40:00Z")
        label = f"Retain SWE generation {product}-{hashlib.sha256(self.policy.encode()).hexdigest()}-2026-11-27-AM"
        publish = ("Verify SWE term and predecessor before publication",
                   "Reconcile and publish Snow Pillow candidate onto current main",
                   "Read back the published generation", label)
        for job, names in ((self.prep, gate.CANDIDATE_STEPS), (self.pub, publish)):
            job.update(run_id=34, head_sha=self.source,
                       steps=[dict(number=i, name=n, status="completed", conclusion="success")
                              for i, n in enumerate(names, 1)])
        self.prep["steps"][0].update(started_at=am["created_at"], completed_at="2026-11-27T17:20:00Z")
        self.api["actions/runs/34/jobs?filter=all&per_page=100"] = dict(total_count=2, jobs=[self.prep, self.pub])
        self.rows.insert(0, am)
        self.assertEqual(self.successor(head=product), (product, "already_delivered"))
        self.assertEqual(self.successor("2026-11-28T07:15:00Z", head=product), (product, None))
        with self.assertRaisesRegex(ValueError, "already charged"):
            gate.zero_binding(self.rows, self.first, product, product, self.api.__getitem__,
                              datetime.fromisoformat("2026-11-27T18:00:00+00:00"), incumbent=self.policy)
        # A verified older-day delivery retires the transition evidence.
        self.rows[:] = [am]
        self.assertEqual(self.successor("2026-11-28T15:07:00Z", head=product), (product, None))

    def test_settlement_handles_release_without_accepting_post_release_drift(self):
        Path(gate.SOURCE[0]).write_text("new reviewed source")
        gate.git("commit", "-qam", "Release changed source")
        source = gate.git("rev-parse", "HEAD")
        identity = dict(path=gate.WORKFLOW, repository=dict(id=gate.REPO_ID),
                        head_repository=dict(id=gate.REPO_ID))
        current = dict(self.current, **identity, head_sha=source)
        boundary = dict(self.prior, **identity, conclusion="failure", updated_at="2026-11-27T01:03:00Z")
        rows = [current, boundary]
        def get(path):
            self.assertEqual(path, f"actions/workflows/{gate.SWE_ID}/runs?per_page=100")
            return dict(total_count=len(rows), workflow_runs=rows)
        policy = f"slots-v1/2026-11-27/{source}/{self.anchor}/after-32"
        def admit():
            with patch.dict(os.environ, SWE_CLEARANCE=policy):
                return gate.standing_generation(source, self.anchor, 32, date(2026,11,27), current,get,"start")
        self.assertEqual(admit(), (self.anchor, None))
        with patch.dict(boundary, created_at=current["created_at"]), self.assertRaisesRegex(ValueError, "checkpoint"):
            admit()
        current["run_number"] += 1
        rows.insert(1,dict(boundary,id=40,run_number=current["run_number"]-1))
        with self.assertRaisesRegex(ValueError, "Unreviewed post-checkpoint"):
            admit()

    def test_standing_workflow_provider_free_duplicate_and_revocation(self):
        workflow = (ROOT/gate.WORKFLOW).read_text()
        prep, publish = workflow.split("  publish-to-main:")
        for step in prep.split("      - name: ")[3:]:
            self.assertIn("steps.gate.outputs.decision == 'acquire'",step.splitlines()[1])
        self.assertIn("needs.prepare-candidate.outputs.decision == 'acquire'",publish)
        self.assertIn(gate.AM_CRON,prep)
        self.assertIn(gate.PM_CRON,prep)
        current = self.current
        authority = f"slots-v1/2026-11-01/{self.anchor}/{self.anchor}/after-1"
        created = gate.created_at(current)
        env = dict(GITHUB_SHA=self.anchor, GITHUB_RUN_ID=str(current["id"]), SWE_CLEARANCE=authority,
                   GITHUB_EVENT_NAME="schedule", SWE_CRON=gate.AM_CRON, GITHUB_REPOSITORY="dbo99/brim-live-data-feeds",
                   GITHUB_REF="refs/heads/main", GITHUB_WORKFLOW_REF=f"dbo99/brim-live-data-feeds/{gate.WORKFLOW}@refs/heads/main",
                   GITHUB_RETENTION_DAYS="90", NRCS_HOLD="false", GITHUB_RUN_ATTEMPT="1",
                   GITHUB_ENV="runner.env",GITHUB_OUTPUT="runner.out",RUNNER_TEMP=".")
        def get(path):
            if path == f"actions/runs/{current['id']}":return current
            if path == f"actions/workflows/{gate.SWE_ID}":return dict(state="active")
            self.fail("Unexpected API read "+path)
        with patch.dict(os.environ,env), patch.object(gate,"github",get), \
                patch.object(gate,"standing_generation",return_value=(self.anchor,"slot_spent")), \
                patch.object(gate,"datetime",wraps=datetime) as clock:
            clock.now.return_value=created
            for event, slot, actor in (("schedule", "", {"type": "User"}),
                                       ("workflow_dispatch", "", {"type": "User"}),
                                       ("workflow_dispatch", "2026-11-27-AM", {"type": "Bot", "id": gate.TRIGGER_ACTOR})):
                Path("runner.out").write_text("")
                Path("summary").write_text("")
                with (patch.dict(os.environ, GITHUB_EVENT_NAME=event, SWE_SLOT=slot, GITHUB_STEP_SUMMARY="summary"),
                      patch.dict(current, event=event, actor=actor)):
                    gate.main("start")
                self.assertEqual(Path("runner.out").read_text(), "decision=slot_spent\n")
                text = Path("summary").read_text()
                self.assertIn("Already charged", text)
                self.assertIn("No new delivery", text)
                self.assertNotIn("already_delivered", text)
            self.assertFalse(Path("runner.env").exists())
            with self.assertRaisesRegex(ValueError,"slot_spent"):gate.main("acquire")
            with patch.object(gate,"check_enabled",side_effect=ValueError("revoked")),self.assertRaisesRegex(ValueError,"revoked"):
                gate.main("start")
            with patch.dict(os.environ,SWE_PREDECESSOR_GENERATION=self.anchor,SWE_CHECKED_SLOT="2026-11-27-AM"):
                gate.main("receipt")
                label=Path("runner.out").read_text().splitlines()[-1]
                import hashlib
                self.assertEqual(label,"generation="+self.anchor+"-"+hashlib.sha256(authority.encode()).hexdigest()+"-2026-11-27-AM")

    def test_published_evening_then_late_duplicate_requires_complete_readback(self):
        import hashlib
        for path in (gate.PRODUCT[1], gate.PRODUCT[3]):
            Path(path).write_text(json.dumps({"current_water_year": 2027, "fetch_end_date": "2026-11-27"}))
        gate.git("commit", "-qam", "Update snow pillow SWE latest feed (run 32)")
        published = gate.git("rev-parse", "HEAD")
        current = dict(self.current, head_sha=published, created_at="2026-11-28T07:10:00Z")
        prior = dict(self.prior, event="workflow_dispatch", created_at="2026-11-28T07:07:00Z")
        policy = f"slots-v1/2026-11-26/{self.anchor}/{self.anchor}/after-31"
        digest = hashlib.sha256(policy.encode()).hexdigest()
        publish = ("Verify SWE term and predecessor before publication",
                   "Reconcile and publish Snow Pillow candidate onto current main",
                   "Read back the published generation", f"Retain SWE generation {published}-{digest}-2026-11-27-PM")
        for job, names in ((self.prep, gate.CANDIDATE_STEPS), (self.pub, publish)):
            job["steps"] = [dict(number=i, name=n, status="completed", conclusion="success")
                            for i, n in enumerate(names, 1)]
        self.prep["steps"][0].update(started_at=prior["created_at"],completed_at="2026-11-28T07:09:00Z")
        api = {"actions/runs/57": current, f"actions/workflows/{gate.SWE_ID}": {"state": "active"},
               f"actions/workflows/{gate.SWE_ID}/runs?per_page=100":
                   {"total_count": 3, "workflow_runs": [current, prior, self.anchor_run]},
               "actions/runs/32/jobs?filter=all&per_page=100": {"total_count": 2, "jobs": [self.prep, self.pub]}}
        env = dict(GITHUB_EVENT_NAME="schedule", SWE_CRON=gate.PM_CRON, GITHUB_SHA=published,
                   GITHUB_RUN_ID="57", GITHUB_RUN_ATTEMPT="1", GITHUB_REF="refs/heads/main",
                   GITHUB_REPOSITORY="dbo99/brim-live-data-feeds", GITHUB_RETENTION_DAYS="35",
                   GITHUB_WORKFLOW_REF=f"dbo99/brim-live-data-feeds/{gate.WORKFLOW}@refs/heads/main",
                   SWE_CLEARANCE=policy, NRCS_HOLD="false", GITHUB_OUTPUT="runner.out")
        with (patch.dict(os.environ, env), patch.object(gate, "github", side_effect=api.__getitem__),
              patch.object(gate, "datetime", wraps=datetime) as clock):
            clock.now.return_value = datetime.fromisoformat("2026-11-28T08:01:43+00:00")
            gate.main("start")
            output = Path("runner.out")
            self.assertEqual(output.read_text(), "decision=already_delivered\n")
            output.write_text("")
            with patch.dict(self.pub["steps"][-1], conclusion="skipped"), self.assertRaisesRegex(ValueError, "readback"):
                gate.main("start")
            self.assertEqual(output.read_text(), "")

    def start_at(self, created, now, cron, *, spent=False, first="2026-11-26", final_now=None):
        # Real predecessor checks use the local fixture remote and its November 25 product.
        event = "workflow_dispatch" if cron is None else "schedule"
        current = dict(self.current, created_at=created, event=event)
        policy = f"slots-v1/{first}/{self.anchor}/{self.anchor}/after-31"
        env = dict(GITHUB_SHA=self.anchor, GITHUB_RUN_ID=str(current["id"]), SWE_CLEARANCE=policy,
                   GITHUB_EVENT_NAME=event, SWE_CRON=cron or "", NRCS_HOLD="false",
                   GITHUB_REF="refs/heads/main", GITHUB_RETENTION_DAYS="35", GITHUB_RUN_ATTEMPT="1",
                   GITHUB_REPOSITORY="dbo99/brim-live-data-feeds", GITHUB_OUTPUT="runner.out",
                   GITHUB_WORKFLOW_REF=f"dbo99/brim-live-data-feeds/{gate.WORKFLOW}@refs/heads/main")
        api = {f"actions/runs/{current['id']}": current, f"actions/workflows/{gate.SWE_ID}": {"state": "active"}}
        output = Path("runner.out")
        output.write_text("")
        checked_at = datetime.fromisoformat(now)
        with (patch.dict(os.environ, env), patch.object(gate, "github", side_effect=api.__getitem__),
              patch.object(gate, "standing_generation", return_value=(self.anchor, spent)),
              patch.object(gate, "datetime", wraps=datetime) as clock):
            clock.now.side_effect = [checked_at, datetime.fromisoformat(final_now or now)]
            gate.main("start")
        return output.read_text().strip()

    def test_slot_progression_and_no_banking(self):
        am = "2026-11-26T15:07:00+00:00"
        pm = "2026-11-27T07:07:00+00:00"
        midnight = "2026-11-27T08:01:43+00:00"
        for created, now, cron, expected in (
            (am, am, gate.AM_CRON, "acquire"),  # recheck the exact Nov 25 predecessor
            (am, am, gate.PM_CRON, "slot_deferred"),
            (pm, midnight, gate.AM_CRON, "slot_deferred"),
            (pm, midnight, gate.PM_CRON, "acquire"),
            (midnight, midnight, None, "acquire"),
        ):
            with self.subTest(created=created, admitted=now, cron=cron):
                self.assertEqual(self.start_at(created, now, cron), "decision=" + expected)
        self.assertEqual(gate.fetch_cutoff(datetime.fromisoformat(am)), date(2026,11,25))
        self.assertEqual(gate.fetch_cutoff(datetime.fromisoformat(pm)), date(2026,11,26))
        for retired in ("47 19 * * *", "20 22 * * *"):
            with self.assertRaisesRegex(ValueError, "Uncleared SWE event"):
                self.start_at(am, am, retired)
        self.assertEqual(self.start_at(am, midnight, gate.AM_CRON), "decision=too_late")

    def test_late_no_work_requires_verified_history_and_matching_product(self):
        evening = "2026-11-27T07:07:00+00:00"
        late = "2026-11-27T15:06:30+00:00"
        self.assertEqual(self.start_at(evening, late, None, spent="slot_spent"), "decision=slot_spent")
        Path(gate.PRODUCT[0]).write_text("unverified product")
        with self.assertRaises(subprocess.CalledProcessError):
            self.start_at(evening, late, gate.PM_CRON, spent="slot_spent")
        self.assertEqual(Path("runner.out").read_text(), "")

    def test_fresh_headroom_and_water_year_refusals_produce_no_grant(self):
        am = "2026-11-27T15:07:00+00:00"
        early = "2026-11-28T05:46:59+00:00"
        self.assertEqual(self.start_at(am, early, gate.AM_CRON), "decision=acquire")
        for final in ("2026-11-28T05:47:00+00:00", "2026-11-28T05:47:01+00:00"):
            self.assertEqual(self.start_at(am, early, gate.AM_CRON, final_now=final), "decision=too_late")
        sept = "2027-10-01T06:07:00+00:00"
        first = "2027-10-01T14:07:00+00:00"
        self.assertEqual(self.start_at(sept,sept,gate.PM_CRON),"decision=water_year_deferred")
        with self.assertRaisesRegex(ValueError, "Outside standing SWE water year"):
            self.start_at(first,first,gate.AM_CRON)
        self.assertEqual(self.start_at(first,first,gate.AM_CRON,first="2027-10-01"),
                         "decision=water_year_deferred")
        # The deferral cannot make a retained WY2027 product a WY2028 anchor.
        pm = "2027-10-02T06:07:00+00:00"
        with self.assertRaisesRegex(ValueError, "unsupported SWE source day"):
            self.start_at(pm,pm,gate.PM_CRON,first="2027-10-01")

    def test_normal_entry_points_with_late_event(self):
        current = dict(self.current, run_number=408, created_at="2026-11-28T07:08:00Z")
        policy = f"slots-v1/2026-11-27/{self.anchor}/{self.anchor}/after-31"
        self.entry_points(current, policy, [self.anchor_run], {}, "")

    def entry_points(self, current, policy, history, evidence, app):
        now = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
        env = dict(GITHUB_SHA=current["head_sha"], GITHUB_RUN_ID=str(current["id"]),
                   SWE_CLEARANCE=policy, SWE_SLOT=app, GITHUB_EVENT_NAME=current["event"],
                   SWE_CRON=gate.PM_CRON if current["event"] == "schedule" else "",
                   GITHUB_REPOSITORY="dbo99/brim-live-data-feeds", GITHUB_REF="refs/heads/main",
                   GITHUB_WORKFLOW_REF=f"dbo99/brim-live-data-feeds/{gate.WORKFLOW}@refs/heads/main",
                   GITHUB_RETENTION_DAYS="35", NRCS_HOLD="false", GITHUB_RUN_ATTEMPT="1", GITHUB_ENV="runner.env",
                   GITHUB_OUTPUT="runner.out", RUNNER_TEMP=".")

        def get(path):
            if path == "actions/runs/57":
                return current
            if path == f"actions/workflows/{gate.SWE_ID}/runs?per_page=100":
                return dict(total_count=len(history)+1, workflow_runs=[current, *history])
            if path in evidence:
                return evidence[path]
            if path.startswith("actions/workflows/") and "/runs?per_page=100&status=" in path:
                return dict(total_count=0, workflow_runs=[])
            if path == f"actions/workflows/{gate.SWE_ID}":
                return dict(state="active")
            if path == "/".join(("actions/runs/57", "jobs?filter=all&per_page=100")):
                return dict(total_count=1,jobs=[dict(id=42,run_id=57,run_attempt=1,
                            head_sha=current["head_sha"],name="prepare-candidate",steps=[])])
            self.fail(f"Unexpected API path {path}")
        with patch.dict(os.environ, env), patch.object(gate, "github", get), \
                patch.object(gate, "GitRecord") as store, \
                patch.object(gate, "datetime", wraps=datetime) as clock:
            store.return_value.read.return_value = ("a"*40, gate.CLEAR)
            clock.now.return_value = now
            for path in (gate.PRODUCT[1], gate.PRODUCT[3]):
                candidate = Path("snow-pillow-candidate/candidate") / path
                candidate.parent.mkdir(parents=True, exist_ok=True)
                candidate.write_text(json.dumps({"fetch_end_date": "2026-11-27", "refresh":{"providers":{"cdec_snow_sensor":{"failure_reason":None}}}}))
            for phase in ("start", "acquire", "publish"):
                gate.main(phase)
            self.assertEqual(Path("runner.env").read_text().splitlines(),
                             ["SNOW_PILLOW_FETCH_END_DATE=2026-11-27",
                              f"SWE_PREDECESSOR_GENERATION={self.anchor}", "SWE_CHECKED_SLOT=2026-11-27-PM"])
            self.assertEqual(Path("runner.out").read_text(), "decision=acquire\n")
            candidate.write_text(json.dumps({"fetch_end_date": "2026-11-26"}))
            with self.assertRaisesRegex(ValueError, "candidate fetch cutoff"):
                gate.main("publish")
            with patch.dict(os.environ, SWE_PREDECESSOR_GENERATION=self.anchor, SWE_CHECKED_SLOT="2026-11-27-PM"):
                gate.main("receipt")
            self.assertEqual(Path("swe-generation.txt").read_text().strip(), self.anchor)
            Path("runner.out").write_text("")
            Path("runner.env").write_text("")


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
            self.assertTrue(gate.skipped_acquisition(dict(conclusion=overall, event="schedule"),skipped,skipped))
            self.assertFalse(gate.skipped_acquisition(dict(conclusion=overall, event="workflow_dispatch"),skipped,skipped))
        self.assertFalse(gate.skipped_acquisition(dict(conclusion="cancelled", event="schedule"),skipped,skipped))
        self.assertFalse(gate.skipped_acquisition(dict(conclusion="success"),skipped,
                                                   dict(conclusion="success",steps=[])))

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

    def test_refused_demand_requires_a_proven_unclaimed_parent(self):
        import cdec_live_jobs as jobs
        from cdec_backoff import CLEAR, Hold
        from cdec_live import HISTORY_RULES, REPO, RULE_PATH
        from cdec_record import REF, blob_id
        from copy import deepcopy

        parent, ticket, next_claim = ("1"*40, "2"*40, "3"*40)
        peer = dict(self.owner, feed="reservoir", run=99)
        run, prep, pub = self.failed_jobs()
        start = "2026-12-04T10:00:02Z"
        steps = [dict(name=n, conclusion="success") for n in jobs.SWE_BEFORE_BUILD] + prep["steps"]
        terminal = dict(name=jobs.TERMINAL_PREFIX, conclusion="skipped")
        steps.insert(len(jobs.SWE_BEFORE_BUILD)+1, terminal)
        prep["steps"] = steps
        for n, step in enumerate(steps, 1):
            step.update(number=n, status="completed")
        receipt = dict(version=1, owner=self.owner, exit=1, transfers=[["NRCS", 9, 200, "ok", "none", True]],
                       ticket=None, control_refused=True, disposition=None, accounting_error=False)
        demand = dict(self.artifact(b"READY\n"), id=71, created_at=start, name=jobs.marker(self.owner, parent))
        revision = "2026-12-01T00:00:00Z"
        data = {
            "rulesets/7": dict(id=7, source=REPO, source_type="Repository", target="branch",
                               conditions=dict(ref_name=dict(include=[REF], exclude=[])), enforcement="active",
                               rules=[dict(type=t) for t in HISTORY_RULES], bypass_actors=[], updated_at=revision),
            RULE_PATH: [dict(type=t, ruleset_id=7, ruleset_source=REPO, ruleset_source_type="Repository")
                        for t in HISTORY_RULES],
        }
        def commit(rev, prior, state):
            import base64
            raw = gate.encode(state)
            blob = blob_id(raw)
            data["git/commits/"+rev] = dict(sha=rev, parents=[dict(sha=prior)], tree=dict(sha=rev))
            entry = dict(mode="100644", type="blob", path="cdec-backoff.json", sha=blob)
            data["git/trees/"+rev] = dict(sha=rev, truncated=False, tree=[entry])
            data["git/blobs/"+blob] = dict(sha=blob, size=len(raw), encoding="base64",
                                           content=base64.b64encode(raw).decode())
        commit(ticket, "d"*40, dict(CLEAR, state="owned", owner=peer))
        commit(parent, ticket, CLEAR)
        ref = dict(type="commit", sha=parent)
        data["git/ref/heads/ops/cdec-backoff"] = dict(ref=REF, object=ref)
        def verify(signals=(demand,), **fields):
            raw = gate.encode(dict(receipt, **fields))
            artifacts = [self.artifact(raw), *signals]
            data["actions/runs/100/artifacts?per_page=100"] = dict(total_count=len(artifacts), artifacts=artifacts)
            with (patch.dict(os.environ, CDEC_RULESET_ID="7", CDEC_RULESET_VERSION=revision, SWE_CLEARANCE=""),
                  patch.object(gate, "recorded_outcome", return_value=(
                      gate.encode(dict(ticket=ticket, record=CLEAR)).decode().strip(), "success"))):
                gate.spent_failure(run, prep, pub, data.__getitem__, download=lambda _: raw)

        verify()
        log = (f"{start} SHA256 digest of uploaded artifact is {jobs.READY_DIGEST}\n"
               f"{start} Finalizing artifact upload\n{start} ::debug::details\n"
               f"{start} Artifact {demand['name']} successfully finalized. Artifact ID 71\n"
               f"{start} Artifact {jobs.spend_name(self.owner)} successfully finalized. Artifact ID 77\n").encode()
        with patch.object(jobs, "recovery_job_log", return_value=log) as saved:
            verify(())
            saved.assert_called_once_with(self.owner["job"])
            for bad in (b"", log + log, log[:-8], log.replace(b"ID 77", b"ID 99"),
                        log.replace(parent.encode(), ticket.encode()),
                        log.replace(b"-100-", b"-101-"), log.replace(jobs.READY_DIGEST.encode(), b"0"*64),
                        log + b"SWE_HTTP reserve CDEC attempt=1"):
                saved.return_value = bad
                with self.assertRaises((ValueError, Hold)):
                    verify(())
        with patch.dict(terminal, conclusion="success"), self.assertRaises(ValueError):
            verify()
        for change in (dict(disposition="clear"), dict(accounting_error=True), dict(control_refused=False),
                       dict(transfers=receipt["transfers"] + [["CDEC", 1, 200, "ok", "none", True]]),
                       dict(transfers=[["NRCS", -1, 0, "transport_error", "unknown", False]])):
            with self.assertRaises((ValueError, Hold)):
                verify(**change)
        for change in (dict(digest="sha256:"+"0"*64), dict(expired=True),
                       dict(name=jobs.marker(self.owner, parent, "continuation"))):
            with self.assertRaises((ValueError, Hold)):
                verify([dict(demand, **change)])
        with self.assertRaises(ValueError):
            verify([demand, dict(demand, id=72)])
        with patch.dict(data["rulesets/7"], enforcement="disabled"), self.assertRaises(Hold):
            verify()
        for state in (dict(CLEAR, state="owned", owner=peer),
                      dict(CLEAR, state="hold", owner=peer, observed=1, until=None,
                           route="/dynamicapp/getAll", http_status=429, redirected=False)):
            with patch.dict(data, deepcopy(data)), self.assertRaises(Hold):
                commit(parent, ticket, state)
                verify()
        ref.update(sha=next_claim)
        commit(next_claim, parent, dict(CLEAR, state="owned", owner=peer))
        comparison = dict(status="ahead", ahead_by=1, merge_base_commit=dict(sha=parent),
                          commits=[data["git/commits/"+next_claim]])
        data[f"compare/{parent}...{next_claim}?per_page=100"] = comparison
        verify()  # Historical debit only. A peer owner still prevents a live claim.
        with patch.dict(comparison, ahead_by=2), self.assertRaises(ValueError):
            verify()
        with patch.dict(comparison["commits"][0], parents=[]), self.assertRaises(ValueError):
            verify()
        commit(next_claim, parent, dict(CLEAR, state="owned", owner=self.owner))
        with self.assertRaisesRegex(ValueError, "Possible CDEC ownership"):
            verify()

    def test_charged_failure_requires_unambiguous_evidence(self):
        from cdec_backoff import Hold
        def receipt(row):
            return gate.encode(dict(version=1, owner=self.owner, exit=11, transfers=[row], ticket=None,
                                    control_refused=False, accounting_error=False, disposition=None))
        measured = receipt(["NRCS", 1, 200, "ok", "none", True])
        self.verify(measured)
        for item in (["NRCS", -1, 0, "transport_error", "unknown", False],
                     ["NRCS", 1, 429, "ok", 501, True], ["NRCS", 1, 403, "ok", "none", True],
                     ["CDEC", -1, 0, "transport_error", "unknown", False]):
            with self.subTest(row=item), self.assertRaises((ValueError, Hold)):
                self.verify(receipt(item))
        with self.assertRaisesRegex(ValueError, "receipt"):
            self.verify(measured, absent=True)
        with self.assertRaisesRegex(ValueError, "failed acquisition"):
            self.verify(measured, pub=dict(conclusion="failure", steps=[]))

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
            # Reconcile the original charge even while the CDEC hold is active.
            gate.spent_failure(run,prep,pub,get,download=lambda i:raw,now=state["observed"])
            with self.assertRaises(Hold):
                gate.can_claim(state, state["observed"])
            with patch.dict(signal,digest="sha256:"+"0"*64),self.assertRaises(Hold):
                gate.spent_failure(run,prep,pub,get,download=lambda i:raw,now=later)

    def test_spent_day_keeps_last_published_generation(self):
        _,prep,pub=self.failed_jobs()
        anchor_id=98
        def event(i,ordinal,creation,**kw):
            row=dict(id=i,run_number=ordinal,head_branch="main",head_sha="a"*40,run_attempt=1,
                     status="completed",event="schedule",workflow_id=gate.SWE_ID,created_at=creation)
            return dict(row,**kw)
        anchor=event(anchor_id,409,"2026-11-29T20:00:00Z",conclusion="success",updated_at="2026-11-29T20:05:00Z")
        failed=event(100,410,"2026-12-04T10:00:00Z",conclusion="failure")
        published="c"*40
        raw=self.measured_exit()
        for stamp,expected in (("2026-12-04T11:00:00Z","slot_spent"),("2026-12-04T15:07:00Z",None),("2026-12-05T11:00:00Z",None)):
            failed["event"]="schedule"
            current=event(112,411,stamp,status="in_progress")
            def get(path):
                if path.startswith("actions/workflows/"):
                    return dict(total_count=3,workflow_runs=[current,failed,anchor])
                if path == "actions/runs/100/artifacts?per_page=100":
                    return dict(total_count=1,artifacts=[self.artifact(raw)])
                self.fail(path)
            for row in (current,failed,anchor):
                row.update(path=gate.WORKFLOW, repository=dict(id=gate.REPO_ID),
                           head_repository=dict(id=gate.REPO_ID))
            for failed_event in ("schedule", "workflow_dispatch"):
                failed["event"]=failed_event
                with (patch.dict(os.environ,SWE_CLEARANCE=f"slots-v1/2026-12-01/{'a'*40}/{published}/after-{anchor_id}"),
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
