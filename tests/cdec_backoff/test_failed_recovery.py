"""Provider-free tests of the terminal ledger and the two independent provider decisions."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import cdec_live_jobs as jobs
from cdec_backoff import CLEAR, Hold
from cdec_live import can_claim, public_state
from cdec_record import encode
from cdec_session import Session, spend_totals
import cdec_live as live
import snow_pillow_daily_gate as gate


class FailureRecovery(unittest.TestCase):
    owner = dict(feed="swe", run=100, job=200, attempt=1, source="a"*40)
    ticket = "1"*40
    unknown = ["CDEC", -1, 0, "transport_error", "unknown", False]

    def test_terminal_source_transition_requires_full_reviewed_closure(self):
        paths = jobs.SOURCE_PATHS + (jobs.PATHS["reservoir"], "scripts/build_cdec_reservoir_latest.R")
        current, historical = "1" * 40, "2" * 40
        changed = set()
        release = jobs.PR110_SOURCE

        def identity(api, revision, subset):
            version = release if revision == historical else revision
            result = dict.fromkeys(subset, version)
            if version in jobs.TERMINAL_RELEASES and version not in jobs.PAGES_TERMINAL_RELEASES:
                result[jobs.PAGES_HELPER] = None
            if revision == historical:
                result.update(dict.fromkeys(changed, "e"*40))
            return result

        with patch.object(jobs, "source_identity", side_effect=identity):
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            with self.assertRaisesRegex(Hold, "Invalid Git identity"):
                jobs.reviewed_terminal_source(None, "unknown", "unknown", paths)
            for path in (*gate.SOURCE, *paths):
                with self.subTest(path=path):
                    changed.add(path)
                    self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths))
                    changed.clear()
            release = jobs.PR131_SOURCE
            self.assertEqual(release, "385c4b37a66fa5a307ea1f1dc8aac0a75efbffe8")
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths, releases=()))
            for path in set(gate.SOURCE + paths):
                with self.subTest(pr131_path=path):
                    changed.add(path)
                    self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths))
                    changed.clear()
            release = jobs.PR130_SOURCE
            self.assertEqual(release, "0a81da67894475807b9f675ddcfc642cf1189355")
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            for restricted in ((), (jobs.PR128_SOURCE, jobs.PR124_SOURCE)):
                self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths, releases=restricted))
            for path in sorted(set(gate.SOURCE + paths)):
                with self.subTest(pr130_path=path):
                    changed.add(path)
                    self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths))
                    changed.clear()
            release = jobs.PR128_SOURCE
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths, releases=()))
            with self.subTest(source=release):
                changed.add(gate.WORKFLOW)
                self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths))
                changed.clear()
            release = jobs.PR124_SOURCE
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths, releases=()))
            for path in set(gate.SOURCE + paths):
                with self.subTest(pages_path=path):
                    changed.add(path)
                    self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths))
                    changed.clear()
            release = jobs.PR123_SOURCE
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths, releases=()))
            release = jobs.PR122_SOURCE
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            changed.add("scripts/snow_pillow_daily_gate.py")
            self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths))
            changed.clear()
            release = jobs.PR107_SOURCE
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            release = jobs.PR104_SOURCE
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            release = jobs.PR102_SOURCE
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            release = current
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            changed.add(gate.WORKFLOW)
            self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths))

    def test_pr134_reservoir_terminal_after_gate_and_helper_change(self):
        # The event is a data-only descendant. Only the successor changes code.
        historical, current = "a"*40, "b"*40
        release = jobs.PR134_SOURCE
        self.assertEqual(release, "d1a0dfddf52e71ab3df51db00b8a05866a501dec")
        paths = jobs.SOURCE_PATHS + (jobs.PATHS["reservoir"], "scripts/build_cdec_reservoir_latest.R")
        previous = dict.fromkeys((*gate.SOURCE, *paths), release)
        successor = previous.copy()
        successor["scripts/snow_pillow_daily_gate.py"] = current
        successor["scripts/cdec_live_jobs.py"] = current
        event = previous.copy()

        def identity(api, revision, subset):
            self.assertEqual(set(subset), set(previous))
            if revision == historical:
                return event
            if revision == current:
                return successor
            return dict.fromkeys(subset, revision)

        with patch.object(jobs, "source_identity", side_effect=identity):
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            for restricted in ((), (jobs.PR131_SOURCE, jobs.PR130_SOURCE)):
                self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths, releases=restricted))
            for path in previous:
                with self.subTest(path=path), patch.dict(event, {path: "e"*40}):
                    self.assertFalse(jobs.reviewed_terminal_source(None, historical, current, paths))

    def test_pr130_terminal_readback_keeps_owner_ticket_and_parent_checks(self):
        # An intervening data commit has the exact old executable tree. The
        # credential-free reader must validate both the tree and terminal proof.
        current, child = "b"*40, "c"*40
        for kind in ("swe", "reservoir"):
            owner = dict(self.owner, feed=kind)
            def identity(api, revision, paths):
                self.assertTrue(set(gate.SOURCE) <= set(paths))
                self.assertIn(jobs.PATHS[kind], paths)
                if kind == "reservoir":
                    self.assertIn("scripts/build_cdec_reservoir_latest.R", paths)
                return dict.fromkeys(paths, jobs.PR130_SOURCE if revision == owner["source"] else revision)

            run = dict(id=owner["run"], head_sha=owner["source"], event="schedule", head_branch="main",
                       path=jobs.PATHS[kind], workflow_id=jobs.WORKFLOW_IDS[kind], run_attempt=1,
                       repository=dict(id=jobs.REPO_ID), head_repository=dict(id=jobs.REPO_ID),
                       status="completed", conclusion="success")
            build = dict(number=1, name=jobs.BUILD[kind], status="completed", conclusion="success")
            mark = dict(build, number=2, name=f"CDEC terminal {self.ticket} clear")
            prep = dict(id=owner["job"], run_id=owner["run"], run_attempt=1, head_sha=owner["source"],
                        name="prepare-candidate", status="completed", conclusion="success", steps=[build, mark])
            endpoint = f"actions/runs/{owner['run']}/attempts/1"
            def api(method, path):
                self.assertEqual(method, "GET")
                return {endpoint: run, endpoint + "/jobs?per_page=100": dict(total_count=1, jobs=[prep])}[path]

            release = dict(parents=[dict(sha=self.ticket)])
            claim = dict(parents=[dict(sha="d"*40)])
            prior = dict(CLEAR, state="owned", owner=owner)
            records = {child: (release, CLEAR), self.ticket: (claim, prior)}
            store = Mock(spec_set=["read_commit"])
            store.read_commit.side_effect = records.__getitem__
            def verify():
                jobs.available_evidence(store, child, CLEAR, None, lambda who, ticket:
                                        jobs.recorded_outcome(api, {"GITHUB_SHA": current}, who, ticket))

            with self.subTest(feed=kind), patch.object(jobs, "source_identity", side_effect=identity):
                verify()
                for obj, change in ((prep, dict(id=201)), (run, dict(run_attempt=2)),
                                    (mark, dict(name="CDEC terminal " + "e"*40 + " clear")),
                                    (claim, dict(parents=[])), (release, dict(parents=[])),
                                    (prior, dict(owner=dict(owner, source="f"*40)))):
                    with patch.dict(obj, change), self.assertRaises(Hold):
                        verify()

    def test_source_identity_proves_legacy_absence_and_rejects_incomplete_trees(self):
        # Mirror authenticated non-recursive trees, including a genuine missing
        # helper in the pre-Pages scripts subtree. Only terminal replay can use it.
        current, old, root, folder = "1"*40, "2"*40, "3"*40, "4"*40
        tree = {root: [dict(path="scripts", type="tree", mode="040000", sha=folder)],
                folder: [dict(path="cdec_live_jobs.py", type="blob", mode="100644", sha="5"*40)]}
        truncated = False
        def api(method, url):
            self.assertEqual(method, "GET")
            sha = url.rsplit("/",1)[1]
            if url == "git/commits/"+old:
                return dict(sha=old, tree=dict(sha=root))
            self.assertEqual(url, "git/trees/"+sha)
            return dict(sha=sha, tree=tree[sha], truncated=truncated)
        paths = ("scripts/cdec_live_jobs.py", jobs.PAGES_HELPER)
        self.assertIn(jobs.PAGES_HELPER, gate.SOURCE)
        self.assertEqual(jobs.source_identity(api, old, paths), {paths[0]:"5"*40, paths[1]:None})
        tree[folder].append(dict(path="pages_release_record.py", type="blob", mode="100644", sha=current))
        self.assertEqual(jobs.source_identity(api, old, paths)[paths[1]], current)
        tree[folder][-1]["mode"] = "120000"
        with self.assertRaises(Hold):
            jobs.source_identity(api, old, paths)
        truncated = True
        with self.assertRaises(Hold):
            jobs.source_identity(api, old, paths)

    def test_certification_controller_never_claims_or_writes(self):
        import tempfile
        source = "b"*40
        run = dict(workflow_id=jobs.WORKFLOW_IDS["swe"], path=jobs.PATHS["swe"], status="in_progress",
                   id=450, run_attempt=1, head_sha=source, head_branch="main", event="workflow_dispatch",
                   head_repository=dict(id=jobs.REPO_ID), repository=dict(id=jobs.REPO_ID))
        prep = dict(run_id=450, id=395, name="prepare-candidate", run_attempt=1, head_sha=source,
                    status="completed", conclusion="skipped", steps=[])
        pub = dict(prep,id=396,name="publish-to-main",status="in_progress",conclusion=None)
        base = "actions/runs/450/attempts/1"
        responses = {base:run, base+"/jobs?per_page=100":dict(total_count=2, jobs=[prep, pub])}
        def api(method, endpoint):
            self.assertEqual(method, "GET")
            return responses[endpoint]
        store = Mock(spec_set=[])
        with tempfile.TemporaryDirectory() as root, patch.object(jobs,"writer_store",return_value=(api,store)):
            path = Path(root)/"event"
            path.write_text(json.dumps(dict(action="requested",repository=run["repository"],workflow_run=run)))
            env = dict(GITHUB_EVENT_NAME="workflow_run",GITHUB_JOB="control",GITHUB_EVENT_PATH=str(path),
                       GITHUB_RUN_ATTEMPT="1",GITHUB_WORKFLOW_SHA=source,GITHUB_SHA=source,
                       GITHUB_ACTIONS="true",GITHUB_REPOSITORY=jobs.REPO,GITHUB_REPOSITORY_ID=str(jobs.REPO_ID),
                       GITHUB_WORKFLOW_REF=jobs.REPO+"/.github/workflows/cdec-live-control.yml@refs/heads/main",
                       GITHUB_REF="refs/heads/main",GITHUB_REF_TYPE="branch",CDEC_MODE="production",CDEC_WAIT_SECONDS="1")
            self.assertIsNone(jobs.control(env))
            with patch.dict(prep,head_sha="f"*40), self.assertRaises(Hold):
                jobs.control(env)
            self.assertFalse(store.mock_calls)

    def test_cancelled_reservoir_requires_matching_phase_and_terminal(self):
        owner = dict(self.owner, feed="reservoir")
        run = dict(path=jobs.PATHS["reservoir"], workflow_id=jobs.WORKFLOW_IDS["reservoir"],
                   repository={"id": jobs.REPO_ID}, head_repository={"id": jobs.REPO_ID},
                   run_attempt=1, id=owner["run"], head_sha=owner["source"], head_branch="main",
                   event="schedule", status="completed", conclusion="cancelled")
        identity = dict(run_id=run["id"], run_attempt=1, head_sha=run["head_sha"], status="completed")
        step = dict(number=1, name=jobs.BUILD["reservoir"], status="completed", conclusion="cancelled",
                    started_at="2026-01-02T10:00:00Z", completed_at="2026-01-02T10:20:00Z")
        mark = dict(number=2, name=f"CDEC terminal {self.ticket} clear", status="completed", conclusion="success")
        prepare = dict(identity, id=owner["job"], name="prepare-candidate", conclusion="cancelled", steps=[step, mark])
        publish = dict(identity, id=201, name="publish-to-main", conclusion="skipped", steps=[])
        binding = dict(id=run["id"], repository_id=jobs.REPO_ID, head_repository_id=jobs.REPO_ID,
                       head_branch="main", head_sha=owner["source"])
        signal = dict(id=1, name=jobs.end_prefix(owner) + self.ticket + "_clear", workflow_run=binding,
                      size_in_bytes=6, digest="sha256:" + jobs.READY_DIGEST, expired=False,
                      created_at="2026-01-02T10:05:00Z")
        base = f"actions/runs/{owner['run']}/attempts/1"
        def outcome(steps, pub, signals):
            replies = {base: run, base + "/jobs?per_page=100": dict(total_count=2, jobs=[dict(prepare, steps=steps), pub]),
                       f"actions/runs/{owner['run']}/artifacts?per_page=100": dict(total_count=len(signals), artifacts=signals)}
            with patch.object(jobs.time, "time", return_value=jobs.utc(step["completed_at"])):
                return jobs.recorded_outcome(lambda method, path: replies[path],
                                             {"GITHUB_SHA": owner["source"]}, owner, self.ticket)
        expected = encode(dict(ticket=self.ticket, record=CLEAR)).decode().strip()
        self.assertEqual(outcome([step, mark], publish, [signal]), (expected, "phase_complete"))
        for steps, pub, signals in (
                ([step], publish, [signal]), ([step, mark], publish, []),
                ([step, mark], publish, [dict(signal, expired=True)]),
                ([step, mark], publish, [dict(signal, workflow_run=dict(binding, head_sha="b"*40))]),
                ([step, mark], publish, [dict(signal, name=signal["name"].replace("_clear", "_hold_G_429_1_None_0"))]),
                ([step, mark], dict(publish, conclusion="success"), [signal])):
            with self.subTest(steps=len(steps), pub=pub["conclusion"], signals=signals), self.assertRaises(Hold):
                outcome(steps, pub, signals)

    def test_accounting_child_cannot_grant_access(self):
        state = dict(CLEAR, state="unresolved", owner=self.owner, ticket=self.ticket, spent_sha256="b"*64)
        self.assertEqual(public_state(state), state)
        with self.assertRaises(Hold):
            can_claim(state, 1900000000)
        for change in (dict(state="clear"), dict(spent_sha256="bad"), dict(until=1)):
            with self.subTest(change=change), self.assertRaises(Hold):
                public_state(dict(state, **change))

    def test_supervisor_finishes_only_positively_observed_phase(self):
        observed = ["CDEC", 0, 200, "ok", "none", True]
        disconnected = ["CDEC", -1, 0, "curl_error_couldnt_connect", "none", False]
        for row, pending, failed, finished in ((observed, None, False, True),
                (disconnected, None, False, True), (self.unknown, None, False, False),
                (observed, ("route", None), False, False), (observed, None, True, False),
                (["CDEC", 0, 429, "ok", 200, True], None, False, False)):
            session = Mock(owner=self.owner, closed=False, failed=failed, accounting_error=False,
                           pending=pending, spend=[row])
            store = Mock(ticket=self.ticket, closed=False, final=None)
            with self.subTest(row=row, pending=pending, failed=failed), patch.object(jobs,"upload_ready") as upload:
                jobs.retain_failed_swe({}, store, session, 1)
                if finished:
                    session.handle.assert_called_once_with({"op":"finish"})
                else:
                    session.handle.assert_not_called()
                self.assertEqual(json.loads(upload.call_args.args[2])["transfers"], [row])

    def test_no_unknown_directive_resolution_from_receipt_alone(self):
        rows = [["NRCS", -1, 0, "curl_error_operation_timedout", "unknown", False], self.unknown]
        raw = encode(dict(version=1, owner=self.owner, exit=1, transfers=rows, control_refused=False,
                          accounting_error=False, ticket=self.ticket, disposition=None))
        digest = hashlib.sha256(raw).hexdigest()
        run = dict(id=100, run_attempt=1, head_sha=self.owner["source"], conclusion="failure")
        prep = dict(id=200, conclusion="failure", steps=[dict(name=n,conclusion=result,
                    started_at="2026-01-01T00:00:00Z",completed_at="2026-01-01T00:01:00Z")
                    for n,result in zip(gate.CANDIDATE_STEPS, ("failure","skipped","skipped"))])
        pub = dict(conclusion="skipped", steps=[])
        artifact = dict(id=55, name=jobs.spend_name(self.owner), expired=False, size_in_bytes=len(raw),
                        digest="sha256:"+digest, created_at="2026-01-01T00:00:30Z",
                        workflow_run=dict(id=100, head_branch="main", head_sha=self.owner["source"],
                        repository_id=jobs.REPO_ID, head_repository_id=jobs.REPO_ID))
        store = Mock()
        store.read.return_value = (self.ticket, dict(CLEAR, state="owned", owner=self.owner))
        def get(path):
            if path.startswith("actions/runs/100/artifacts?"):
                return dict(total_count=1, artifacts=[copy.deepcopy(artifact)])
            self.assertEqual(path, "compare/"+self.ticket+"..."+self.ticket+"?per_page=2")
            return dict(status="identical", commits=[], merge_base_commit=dict(sha=self.ticket))
        for option, reason in (("", "NRCS"), (";nrcs="+"0"*64, "NRCS"),
                               (";nrcs="+digest, "CDEC failure ticket")):
            with self.subTest(option=option), patch.dict(os.environ, SWE_CLEARANCE="slots-v1/test"+option), \
                    patch.object(gate, "GitRecord", return_value=store), self.assertRaisesRegex(ValueError,reason):
                gate.spent_failure(run, prep, pub, get, download=lambda _:raw)

    def test_manual_disposition_requires_bound_controller_and_direct_children(self):
        from datetime import datetime, timezone
        now = 1800000000
        actor, run_id, slot = 12, 91, 14
        source, blocked, child = "c"*40, "2"*40, "3"*40
        owner, ticket = self.owner, self.ticket
        digest, graph = "d"*64, "e"*64
        record = dict(CLEAR, state="unresolved", owner=owner, ticket=ticket, spent_sha256=digest)
        evidence = record, (51, graph, [self.unknown])
        decision = "/".join(map(str, ("resolve-cdec",source,actor,slot,now+60,ticket,ticket,
                            owner["run"],owner["job"],owner["source"],51,digest,graph)))
        env = dict(SWE_RECOVERY=decision, GITHUB_JOB="control", GITHUB_ACTIONS="true",
                   GITHUB_EVENT_NAME="workflow_dispatch", CDEC_MODE="production", GITHUB_REPOSITORY=jobs.REPO,
                   GITHUB_REPOSITORY_ID=str(jobs.REPO_ID), GITHUB_RUN_ATTEMPT="1", GITHUB_REF="refs/heads/main",
                   GITHUB_WORKFLOW_REF=jobs.REPO+"/"+jobs.RECOVERY_WORKFLOW+"@refs/heads/main",
                   SWE410_CLEARANCE_ABSENT="true", SHARED_PROVIDER_HOLD="false", GITHUB_SHA=source,
                   GITHUB_WORKFLOW_SHA=source, GITHUB_ACTOR_ID=str(actor), GITHUB_RUN_ID=str(run_id))
        event = dict(inputs=dict(swe410_decision=decision), repository=dict(id=jobs.REPO_ID), sender=dict(id=actor))
        run = dict(event="workflow_dispatch",workflow_id=jobs.RECOVERY_ID,path=jobs.RECOVERY_WORKFLOW,
                   id=run_id,repository=dict(id=jobs.REPO_ID),head_repository=dict(id=jobs.REPO_ID),
                   head_branch="main",head_sha=source,run_attempt=1,run_number=slot,actor=dict(id=actor),
                   triggering_actor=dict(id=actor),status="in_progress",
                   created_at=datetime.fromtimestamp(now-1,timezone.utc).isoformat())
        responses = {"actions/workflows/288862661":dict(state="disabled_manually"),
                     "actions/workflows/437830969":dict(state="active"),"actions/runs/91/attempts/1":run}
        def read(method, path):
            self.assertEqual(method,"GET")
            return responses[path]
        states = {ticket:({},dict(CLEAR,state="owned",owner=owner))}
        store = Mock()
        store.tip.side_effect = lambda: next(reversed(states))
        store.read_commit.side_effect = states.__getitem__
        def append(parent,value):
            self.assertEqual(parent,store.tip())
            new = blocked if parent == ticket else child
            states[new] = dict(parents=[dict(sha=parent)]),value
            return new
        store.replace.side_effect = append
        with patch.object(jobs,"writer_store",return_value=(read,store)), \
                patch.object(jobs,"failure_evidence",return_value=evidence), \
                patch.object(jobs.time,"time",return_value=now), patch.object(jobs,"output") as output:
            for overrides in (dict(run_number=slot+1),dict(run_attempt=2)):
                with patch.dict(run,overrides),self.assertRaises(Hold):
                    jobs.recover_failed(env,event)
            store.replace.assert_not_called()
            jobs.recover_failed(env,event)
            self.assertEqual([states[k][1] for k in (blocked,child)], [record,CLEAR])
            output.assert_called_once_with("recovered",child)
            with self.assertRaisesRegex(Hold,"Stale recovery decision"):
                jobs.recover_failed(env,event)



    def test_decision_extensions_do_not_restart_rolling_lineage(self):
        base = "slots-v1/eligible"
        option = "nrcs="+"a"*64
        self.assertEqual(gate.standing_bindings(base+";"+option), (base,{option}))
        for raw in (base+";"+option+";"+option, base+";cdec="+"a"*64, "schedule/...;"+option):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                gate.standing_bindings(raw)



class ReceiveReview(unittest.TestCase):
    """Exercise the read-only screen and the separate write boundary."""

    def setUp(self):
        self.rev, self.ticket, self.base = ("1"*40, "2"*40, "3"*40)
        old = dict(feed="swe", run=11, job=21, attempt=1, source="a"*40)
        self.next = dict(old, run=12, job=22)
        clearance = f"slots-v1/2026-01-01/{old['source']}/{'b'*40}/after-10"
        self.rule = "swe-recv-next-day-v1/" + hashlib.sha256(clearance.encode()).hexdigest() + "/standing"
        self.env = dict(GITHUB_SHA=old["source"], CDEC_RULESET_ID="12", CDEC_ROOT=self.base,
                        CDEC_RULESET_VERSION="2025-12-01T00:00:00Z", SWE_CLEARANCE=clearance,
                        CDEC_RECEIVE_RULE=self.rule, SHARED_PROVIDER_HOLD="false")
        self.rows = [["NRCS", 7, 200, "ok", "none", True],
                     ["CDEC", -1, 0, "transport_error", "unknown", False]]
        receipt = dict(version=2, owner=old, ticket=self.ticket, transfers=self.rows, products=["b"*64]*4)
        digest = hashlib.sha256(encode(receipt)).hexdigest()
        self.state = dict(CLEAR, state="unresolved", owner=old, ticket=self.ticket, spent_sha256=digest,
                          component=dict(controller=13, artifact=14, receipt=receipt))
        self.store = Mock()
        self.store.read.return_value = (self.rev, self.state)
        self.store.tip.return_value = self.rev
        self.records = {self.rev: ({"parents":[{"sha":self.ticket}]}, self.state),
                        self.ticket: ({"parents":[{"sha":self.base}]}, dict(CLEAR, state="owned", owner=old)),
                        self.base: ({"parents":[]}, CLEAR)}
        self.store.read_commit.side_effect = self.records.__getitem__
        self.log = (b"2026-01-02T16:04:00Z SWE CDEC unverified headers: result=curl_error_recv_error header_bytes=0 status=0\n"
                    b"2026-01-02T16:04:01Z SWE_HTTP CDEC attempts=1 status=0 body_bytes=NA cumulative_charge=4194311\n")
        self.now = gate.datetime.fromisoformat("2026-01-03T16:04:00+00:00")
        done = dict(status="completed", conclusion="success")
        run = dict(done, head_branch="main", head_sha=old["source"], run_attempt=1, path=gate.WORKFLOW,
                   workflow_id=gate.SWE_ID, event="schedule", repository={"id":jobs.REPO_ID},
                   head_repository={"id":jobs.REPO_ID}, id=11, run_number=1,
                   created_at="2026-01-02T16:00:00Z", updated_at="2026-01-02T16:10:00Z")
        self.current = dict(run, id=12, run_number=2, created_at="2026-01-03T16:00:00Z",
                            status="in_progress", conclusion=None)
        sequence = [dict(done, name=s, number=i+1) for i,s in enumerate(jobs.SWE_BEFORE_BUILD)]
        build = dict(done, name=gate.BUILD, number=11, started_at="2026-01-02T16:03:00Z",
                     completed_at="2026-01-02T16:05:00Z")
        marker = dict(done, number=12, name=f"CDEC terminal component {self.ticket} {digest}")
        prep = dict(done, run_id=11, id=21, name="prepare-candidate", head_sha=old["source"],
                    run_attempt=1, steps=sequence + [build,marker])
        prep["steps"].extend(dict(done, number=13+i, name=name)
                             for i, name in enumerate(gate.CANDIDATE_STEPS[1:]))
        pub = [dict(done, name=s) for s in ("Verify SWE term and predecessor before publication",
               "Reconcile and publish Snow Pillow candidate onto current main",
               "Read back the published generation", f"Retain SWE generation {'c'*40}-{'d'*64}-2026-01-02-AM")]
        self.next_job = dict(prep, id=22, run_id=12, status="in_progress", conclusion=None,
                             started_at="2026-01-03T16:01:00Z",
                             steps=copy.deepcopy(sequence) + [dict(build, status="in_progress", conclusion=None,
                                                                  started_at="2026-01-03T16:03:00Z", completed_at=None)])
        attestation = dict(done, name="Verified CDEC component " + self.rev)
        self.pages = {f"actions/workflows/{gate.SWE_ID}": {"state":"active"}}
        for row, graph in [
            (run, [prep,dict(prep,id=23,name="publish-to-main",steps=pub)]),
            (self.current, [self.next_job]),
            (dict(run, id=13, workflow_id=jobs.RECOVERY_ID, path=jobs.RECOVERY_WORKFLOW, event="workflow_run"),
             [dict(prep,id=24,run_id=13,name="control",steps=[attestation])]),
        ]:
            path = f"actions/runs/{row['id']}/attempts/1"
            self.pages[path] = row
            self.pages[path+"/jobs?per_page=100"] = dict(total_count=len(graph), jobs=graph)
        self.store.api.side_effect = lambda method,path: self.pages[path] if method=="GET" else self.fail(method)

    def review(self):
        with patch.object(jobs, "verify_rules"), patch.object(jobs, "recovery_job_log", return_value=self.log):
            return jobs.review_receive_claim(self.store, self.env, self.next, self.now)

    def test_later_day_preserves_unknown_and_duplicate_review_never_spends(self):
        before = encode(self.state)
        for _ in range(2):
            self.assertEqual(self.review(), (self.rev, self.next))
        self.assertEqual(encode(self.state), before)
        self.store.replace.assert_not_called()
        with self.assertRaises(Hold):
            can_claim(self.state, int(self.now.timestamp()))

    def test_revocation_and_host_wide_holds(self):
        for rule in (None,"off","unreviewed"):
            with patch.dict(self.env, CDEC_RECEIVE_RULE=rule), self.assertRaises(Hold):
                self.review()
        with patch.dict(self.env, SHARED_PROVIDER_HOLD="true"), self.assertRaises(Hold):
            self.review()
        with patch.dict(self.next, feed="reservoir"), self.assertRaises(Hold):
            self.review()
        with patch.dict(self.pages[f"actions/workflows/{gate.SWE_ID}"], state="disabled_manually"), self.assertRaises(ValueError):
            self.review()
        with patch.dict(self.state, state="hold"), self.assertRaises(Hold):
            self.review()

    def test_repeated_failure_crashed_owner_and_conflict(self):
        with patch.dict(self.records, {self.base: ({}, self.state)}), self.assertRaises(Hold):
            self.review()
        self.store.tip.return_value = "7"*40
        with self.assertRaises(Hold):
            self.review()
        self.store.read.return_value = (self.ticket, self.records[self.ticket][1])
        with self.assertRaises(Hold):
            self.review()

    def test_spent_slot_same_day_and_failed_admission(self):
        for created in ("2026-01-02T17:00:00Z", "2026-01-03T07:12:00Z", "2026-01-03T10:00:00Z"):
            with patch.dict(self.current, created_at=created), \
                    patch.dict(self.next_job["steps"][-1], started_at=created), \
                    patch.object(self, "now", gate.created_at(self.current)), \
                    self.assertRaisesRegex(Hold, "later ordinary SWE day"):
                self.review()
        with patch.dict(self.next_job["steps"][8], conclusion="failure"), self.assertRaises(Hold):
            self.review()

    def test_incomplete_or_contradictory_evidence(self):
        original = self.log
        for log in (b"", original*2, original.splitlines()[0], original.replace(b"recv",b"send"),
                    original.replace(b"header_bytes=0",b"header_bytes=1"), original.replace(b"4194311",b"0")):
            self.log = log
            with self.assertRaises(Hold):
                self.review()
        self.log = original
        with patch.dict(self.current, run_attempt=2), self.assertRaises(Hold):
            self.review()
        with patch.dict(self.pages["actions/runs/13/attempts/1"], conclusion="failure"), self.assertRaises(Hold):
            self.review()
        with patch.dict(self.state, spent_sha256="a"*64), self.assertRaises(Hold):
            self.review()
        for status in (403,429):
            self.rows[0][2] = status
            with self.assertRaises(Hold):
                self.review()


    def test_midnight_charge_and_publication_evidence(self):
        prior = self.pages["actions/runs/11/attempts/1"]
        prep, pub = self.pages["actions/runs/11/attempts/1/jobs?per_page=100"]["jobs"]
        with patch.dict(pub["steps"][-1], conclusion="failure"), self.assertRaises(Hold):
            self.review()
        with patch.dict(self.records, {self.base: ({"parents":[{"sha":self.ticket}]}, CLEAR)}), self.assertRaises(Hold):
            self.review()
        prior.update(created_at="2026-01-03T07:08:00Z", updated_at="2026-01-03T08:08:00Z")
        prep["steps"][10].update(started_at="2026-01-03T07:57:00Z", completed_at="2026-01-03T08:06:00Z")
        pub["steps"][-1]["name"] = pub["steps"][-1]["name"].replace("-AM", "-PM")
        self.log = self.log.replace(b"02T16:", b"03T08:")
        with self.assertRaisesRegex(Hold, "later ordinary SWE day"):
            self.review()
        self.now += gate.timedelta(days=1)
        self.current.update(created_at="2026-01-04T16:00:00Z")
        self.next_job["steps"][-1].update(started_at="2026-01-04T16:03:00Z")
        self.assertEqual(self.review()[0], self.rev)

    def connected(self):
        # Two authenticated API views, one in-memory Git ref. Exercise the
        # actual non-force adapter including its final interlock and readback.
        self.head, self.updates, self.artifacts = self.rev, [], []
        self.inject = lambda: None
        self.before_patch = lambda: None
        self.env.update(GITHUB_ACTIONS="true", GITHUB_REPOSITORY=jobs.REPO,
                        GITHUB_WORKFLOW_SHA=self.next["source"], GITHUB_RUN_ATTEMPT="1",
                        GITHUB_REPOSITORY_ID=str(jobs.REPO_ID), GITHUB_REF="refs/heads/main",
                        GITHUB_REF_TYPE="branch", GITHUB_JOB="control", GITHUB_EVENT_NAME="workflow_run",
                        GITHUB_WORKFLOW_REF=jobs.REPO+"/"+jobs.RECOVERY_WORKFLOW+"@refs/heads/main",
                        CDEC_MODE="production", CDEC_WAIT_SECONDS="120", GH_TOKEN="unused")
        self.event = dict(action="requested", repository=self.current["repository"], workflow_run=self.current)
        self.parent = jobs.producer_context(self.env, self.event)
        self.parent["GITHUB_JOB"] = "prepare-candidate"
        self.pages["actions/workflows/"+str(jobs.RECOVERY_ID)] = {"state":"active"}
        self.pages["rulesets/12"] = dict(id=12, source=live.REPO, source_type="Repository",
            enforcement="active", target="branch", conditions={"ref_name":{"include":[live.REF],"exclude":[]}},
            rules=[dict(type=r) for r in live.HISTORY_RULES], bypass_actors=[],
            updated_at=self.env["CDEC_RULESET_VERSION"])
        self.pages[live.RULE_PATH] = [dict(type=r, ruleset_id=12, ruleset_source=live.REPO,
                                           ruleset_source_type="Repository") for r in live.HISTORY_RULES]
        self.writer = jobs.PublicGitRecord(self.api, 12, self.env["CDEC_RULESET_VERSION"])
        self.writer.tip = lambda: self.head
        self.writer.read_commit = self.records.__getitem__
        clock = patch.object(jobs.time, "time", return_value=self.now.timestamp())
        log = patch.object(jobs, "recovery_job_log", return_value=self.log)
        for mocked in (clock, log):
            mocked.start()
            self.addCleanup(mocked.stop)
        with patch.object(jobs, "LiveAPI", return_value=self.api), patch.object(jobs, "GitRecord", return_value=self.writer):
            _, self.collector = jobs.prepare_store(self.parent, self.signal, self.terminal)
        self.session = Session(self.collector, self.next, clock=lambda: self.now.timestamp())
        self.begin = dict(op="begin", route="/dynamicapp/req/JSONDataServlet")

    def api(self, method, path, body=None):
        if method == "GET":
            if path.startswith("actions/runs/12/artifacts?"):
                rows = [r for r in self.artifacts if "&name=" not in path or path.endswith("="+r["name"])]
                return dict(total_count=len(rows), artifacts=rows)
            return self.pages[path]
        if (method, path) == ("POST", "git/trees"):
            self.pending = json.loads(body["tree"][0]["content"])
            return {"sha":"b"*40}
        if (method, path) == ("POST", "git/commits"):
            rev = "%040x" % len(self.records)
            row = dict(sha=rev, parents=[dict(sha=p) for p in body["parents"]], tree=dict(sha=body["tree"]))
            self.records[rev] = row, self.pending
            self.inject()
            return row
        self.assertEqual((method, path, body["force"]), ("PATCH", "git/"+live.REF, False))
        self.before_patch()
        if self.records[body["sha"]][0]["parents"] != [{"sha":self.head}]:
            raise Hold("Stale sibling")
        self.head = body["sha"]
        self.updates.append(self.head)

    def select(self):
        result = jobs.swe_cdec_activity(self.writer, self.parent, int(self.now.timestamp()), self.collector)
        self.collector.cdec_excluded = result == "skip"
        return result

    def upload(self, name):
        self.artifacts.append(dict(id=100+len(self.artifacts), name=name, expired=False, size_in_bytes=6,
            digest="sha256:"+jobs.READY_DIGEST, created_at="2026-01-03T16:04:00Z",
            workflow_run=dict(id=12, repository_id=jobs.REPO_ID, head_repository_id=jobs.REPO_ID,
                              head_branch="main", head_sha=self.next["source"])))

    def signal(self, name):
        self.assertIsNone(self.session.pending)
        self.assertIsNone(self.session.ticket)
        self.upload(name)
        jobs.receive_claim(self.writer, self.env, self.parent, self.next, self.rev, self.rule)

    def terminal(self, raw):
        self.upload(jobs.end_prefix(self.next)+jobs.terminal_label(raw).replace(" ", "_"))
        evidence = jobs.phase_receipt(self.api, "swe", self.next, self.session.ticket, self.next_job)
        jobs.finish_owned(self.writer, self.next, self.session.ticket, *evidence, int(self.now.timestamp()))
        self.assertTrue(jobs.terminal_committed(self.writer, self.session.ticket, self.next, json.loads(raw)["record"]))

    def test_connected_session_claim_and_terminal(self):
        self.connected()
        original = encode(self.state)
        # Selection runs before the new build step needs to be visible.
        with patch.dict(self.next_job, steps=self.next_job["steps"][:-1]):
            self.assertEqual(self.select(), "allowed")
        self.assertEqual(self.updates, [])
        self.assertEqual(self.session.message(encode(self.begin)), b"OK\n")
        ticket = self.session.ticket
        self.assertEqual(self.writer.read(), (ticket, dict(CLEAR, state="owned", owner=self.next)))
        self.assertEqual(self.records[ticket][0]["parents"], [{"sha":self.rev}])
        self.session.handle(dict(op="reserve", provider="CDEC"))
        self.session.handle(dict(op="measurement", size=9, code=200, kind="ok", complete_headers=True, retry=[]))
        self.session.handle(dict(op="response", status=200, retry_after=[]))
        self.session.handle(dict(op="finish"))
        self.assertTrue(self.session.finished)
        self.assertEqual(self.writer.read()[1], CLEAR)
        self.assertEqual(len(self.updates), 2)
        self.assertEqual(encode(self.state), original)
        self.assertEqual(spend_totals(self.rows)[1:], (7,4194311))
        self.assertEqual(spend_totals(self.session.spend)[1:], (9,9))
        with self.assertRaises(Hold):
            jobs.receive_claim(self.writer, self.env, self.parent, self.next, self.rev, self.rule)
        self.assertEqual(len(self.updates), 2)

    def test_final_revocation_before_nonforce_update(self):
        self.connected()
        self.upload(jobs.marker(self.next, self.rev, self.rule))
        for mapping, fields in [
                (self.env, {"CDEC_RECEIVE_RULE":""}),
                (self.env, {"CDEC_RECEIVE_RULE":self.rule.replace("standing","1")}),
                (self.env, {"CDEC_RECEIVE_RULE":self.rule.replace("standing","4000000000")}),
                (self.env, {"SWE_CLEARANCE":""}), (self.env, {"SHARED_PROVIDER_HOLD":"true"}),
                (self.pages["actions/workflows/"+str(gate.SWE_ID)], {"state":"disabled_manually"}),
                (self.pages["actions/workflows/"+str(jobs.RECOVERY_ID)], {"state":"disabled_manually"}),
                (self.next_job, {"status":"completed"}), (self.next_job["steps"][8], {"conclusion":"failure"}),
                (self.artifacts[0], {"created_at":"2026-01-03T16:03:00Z"}),
                (self.artifacts[0], {"name":jobs.marker(self.next, self.rev)})]:
            with self.subTest(field=list(fields)), patch.dict(mapping):
                self.inject = lambda: mapping.update(fields)
                with self.assertRaises((Hold,ValueError)):
                    jobs.receive_claim(self.writer, self.env, self.parent, self.next, self.rev, self.rule)
                self.assertEqual((self.head, self.updates), (self.rev, []))

    def test_signal_conflict_and_no_grant_before_positive_readback(self):
        self.connected()
        self.assertEqual(self.select(), "allowed")
        rival = dict(self.next, run=40, job=41)
        self.records["f"*40] = dict(parents=[dict(sha=self.rev)]), dict(CLEAR,state="owned",owner=rival)
        self.before_patch = lambda: setattr(self, "head", "f"*40)
        self.assertEqual(self.session.message(encode(self.begin)), b"HOLD\n")
        self.assertEqual(self.writer.read()[1]["owner"], rival)
        self.assertIsNone(self.session.ticket)
        self.assertEqual(self.session.spend, [])
        self.assertEqual(self.updates, [])

    def test_independent_skip_and_stale_selection(self):
        self.connected()
        with patch.dict(self.parent, CDEC_RECEIVE_RULE=""):
            self.assertEqual(self.select(), "skip")
        self.session.handle(dict(op="reserve", provider="NRCS"))
        self.session.handle(dict(op="measurement", size=7, code=200, kind="ok", complete_headers=True, retry=[]))
        self.assertEqual(self.session.message(encode(self.begin)), b"HOLD\n")
        self.assertEqual(spend_totals(self.session.spend)[0], {"NRCS":1, "CDEC":0})
        self.assertEqual(self.select(), "allowed")
        self.head = self.base
        with self.assertRaises(Hold):
            self.collector.read()
        self.assertEqual(self.updates, [])

    def test_interrupted_terminal_preserves_owner_and_cannot_chain(self):
        self.connected()
        self.assertEqual(self.select(), "allowed")
        self.session.handle(self.begin)
        ticket = self.session.ticket
        self.session.handle(dict(op="reserve", provider="CDEC"))
        # No finally-release on a crash after reservation.
        self.assertEqual(spend_totals(self.session.spend)[2], 4194304)
        self.assertEqual(self.writer.read()[1]["state"], "owned")
        with self.assertRaises(Hold):
            self.select()
        self.session.handle(dict(op="measurement", size=-1, code=0, kind="transport_error",
                                 complete_headers=False, retry=[]))
        self.assertTrue(self.session.component_interrupted)
        self.assertEqual(self.session.message(encode({"op":"finish"})), b"HOLD\n")
        self.assertEqual(self.updates, [ticket])
        self.assertEqual(self.records[ticket][0]["parents"], [{"sha":self.rev}])
        self.assertNotEqual(self.records[self.rev][1], CLEAR)

    def test_second_interrupt_seals_ledger_but_never_chains(self):
        self.connected()
        self.assertEqual(self.select(), "allowed")
        self.session.handle(dict(op="reserve", provider="NRCS"))
        self.session.handle(dict(op="measurement", size=12, code=200, kind="ok", complete_headers=True, retry=[]))
        self.session.handle(self.begin)
        ticket = self.session.ticket
        self.session.handle(dict(op="reserve", provider="CDEC"))
        self.session.handle(dict(op="measurement", size=-1, code=0, kind="transport_error",
                                 complete_headers=False, retry=[]))
        with patch.object(jobs, "product_binding", return_value=["b"*64]*4), \
                patch.object(jobs, "upload_ready") as upload, patch.object(jobs, "output") as output:
            jobs.close_component(dict(self.parent,GITHUB_WORKSPACE="."), self.collector, self.session, Path("."))
        name, _, raw = upload.call_args.args
        digest = hashlib.sha256(raw).hexdigest()
        output.assert_called_once_with("marker", f"component {ticket} {digest}")
        self.upload(name)
        self.artifacts[-1].update(size_in_bytes=len(raw), digest="sha256:"+digest)
        done = dict(status="completed", conclusion="success")
        self.next_job["steps"][-1].update(done, completed_at="2026-01-03T16:05:00Z")
        self.next_job["steps"].append(dict(done, number=12, name="CDEC terminal "+output.call_args.args[1]))
        child = jobs.account_component(self.writer, dict(self.env,GITHUB_RUN_ID="15"),
                                       self.next,ticket,digest,self.next_job,download=lambda *_:raw)
        self.next_job.update(done)
        self.current.update(done)
        controller = "actions/runs/15/attempts/1"
        self.pages[controller] = dict(self.pages["actions/runs/13/attempts/1"], id=15)
        self.pages[controller+"/jobs?per_page=100"] = dict(total_count=1,jobs=[
            dict(self.next_job, name="control", id=25, run_id=15,
                 steps=[dict(done, name="Verified CDEC component "+child)])])
        second = jobs.verify_component_child(self.writer, child, self.env)
        self.assertEqual(spend_totals(second["component"]["receipt"]["transfers"])[2], 4194316)
        self.assertEqual(spend_totals(self.rows)[2], 4194311)
        with self.assertRaisesRegex(Hold, "No fresh CDEC episode"):
            jobs.review_receive_claim(self.writer,self.env,dict(self.next,run=16,job=26),
                                      self.now+gate.timedelta(days=1))
        self.assertEqual(self.updates, [ticket,child])
        with self.assertRaises(Hold):
            can_claim(second,int(self.now.timestamp()))

    def test_legitimate_rule_expiry_and_signal_loss(self):
        self.connected()
        with patch.dict(self.parent, CDEC_RECEIVE_RULE=self.rule.replace("standing",str(int(self.now.timestamp())))):
            self.assertEqual(self.select(),"skip")
        self.assertEqual(self.select(),"allowed")
        self.collector.signal = lambda _: None
        self.collector.wait_seconds = 0
        self.assertEqual(self.session.message(encode(self.begin)), b"HOLD\n")
        self.assertEqual((self.updates,self.session.spend), ([],[]))

    def test_only_immutable_git_reads_are_shared(self):
        api = Mock()
        read = jobs.receive_reads(api)
        for path in ("git/trees/"+self.base, "git/ref/heads/ops/cdec-backoff", "actions/workflows/288862661",
                     "rulesets/12", "actions/runs/12/attempts/1", "actions/runs/12/artifacts?per_page=100"):
            api.reset_mock()
            read("GET",path)
            read("GET",path)
            self.assertEqual(api.call_count, 1 if path.startswith("git/trees/") else 2)

    def test_controller_poll_consumes_bound_demand_once(self):
        import tempfile

        self.connected()
        self.upload(jobs.marker(self.next, self.rev, self.rule))

        def progress(_):
            # Simulate the collector's terminal signal only after positive ownership.
            self.assertEqual(self.updates, [self.head])
            self.assertEqual(self.writer.read()[1], dict(CLEAR, state="owned", owner=self.next))
            self.upload(jobs.end_prefix(self.next)+self.head+"_clear")

        with tempfile.TemporaryDirectory() as directory, patch.object(jobs.time,"sleep",side_effect=progress), \
                patch.object(jobs, "writer_store", return_value=(self.api, self.writer)):
            path = Path(directory)/"requested"
            path.write_bytes(encode(self.event))
            self.env["GITHUB_EVENT_PATH"] = str(path)
            jobs.control(self.env)
        self.assertEqual(len(self.updates), 2)
        self.assertEqual(self.writer.read()[1], CLEAR)

    def test_interrupted_terminal_update_retains_ownership(self):
        self.connected()
        self.assertEqual(self.select(), "allowed")
        self.session.handle(self.begin)
        self.session.handle(dict(op="reserve", provider="CDEC"))
        self.session.handle(dict(op="measurement", size=9, code=200, kind="ok", complete_headers=True, retry=[]))
        self.session.handle(dict(op="response", status=200, retry_after=[]))
        self.before_patch = lambda: (_ for _ in ()).throw(Hold("Dropped terminal update"))
        self.assertEqual(self.session.message(encode({"op":"finish"})), b"HOLD\n")
        self.assertFalse(self.session.finished)
        self.assertEqual(self.writer.read()[1]["state"], "owned")
        self.assertEqual(spend_totals(self.session.spend)[2], 9)
        self.assertEqual(self.updates, [self.session.ticket])

    def test_ordinary_clear_and_reservoir_exclusion(self):
        self.connected()
        with self.assertRaises(Hold):
            jobs.claim_waiting(self.writer, dict(self.next,feed="reservoir"), int(self.now.timestamp()),
                               self.rev, jobs.authenticator(self.api,self.env))
        self.head = self.base
        self.assertEqual(self.select(), "allowed")
        owner = dict(self.next, feed="reservoir")
        ticket = jobs.claim_waiting(self.writer, owner, int(self.now.timestamp()), self.base,
                                    jobs.authenticator(self.api,self.env))
        self.assertEqual(self.writer.read(), (ticket, dict(CLEAR,state="owned",owner=owner)))


class InterruptedControl(unittest.TestCase):
    def test_recovery_https_hops_and_refusals(self):
        from contextlib import redirect_stdout
        from email.message import Message
        import io

        storage = "https://actionsabc.blob.core.windows.net/log?sig=private"
        def response(code, location=None, body=b""):
            reply = io.BytesIO(body)
            reply.status = code
            reply.headers = Message()
            if location:
                reply.headers["Location"] = location
            return reply

        cases = [
            ([response(200, body=b"data")], True),
            ([response(302, storage), response(200, body=b"data")], True),
            ([response(403)], False),
            ([response(302, "http://actionsabc.blob.core.windows.net/private")], False),
            ([response(302, "https://user@actionsabc.blob.core.windows.net/private")], False),
            ([response(302, "https://actionsabc.blob.core.windows.net.invalid/private")], False),
            ([response(302, storage), response(302, storage)], False),
            ([response(302, storage), response(503)], False),
            ([response(200, body=b"oversize")], False),
        ]
        for replies, success in cases:
            with self.subTest(statuses=[r.status for r in replies]), patch("http.client.HTTPSConnection") as connect:
                connections = [Mock() for _ in replies]
                connect.side_effect = connections
                for conn, reply in zip(connections, replies):
                    conn.getresponse.return_value = reply
                log = io.StringIO()
                with patch.dict(os.environ, GH_TOKEN="dummy"), redirect_stdout(log):
                    if success:
                        self.assertEqual(jobs.recovery_bytes("actions/jobs/42/logs", 4), b"data")
                    else:
                        with self.assertRaises(Hold):
                            jobs.recovery_bytes("actions/jobs/42/logs", 4)
                self.assertEqual(connect.call_count, len(replies))
                self.assertNotIn("private", log.getvalue())
                self.assertNotIn("dummy", log.getvalue())
                self.assertEqual(connect.call_args_list[0].args, ("api.github.com",))
                self.assertEqual(connections[0].request.call_args.kwargs["headers"]["Authorization"], "Bearer dummy")
                if len(connections) == 2:
                    self.assertEqual(connect.call_args_list[1].args, ("actionsabc.blob.core.windows.net",))
                    self.assertNotIn("Authorization", connections[1].request.call_args.kwargs["headers"])

    def test_nested_recovery_failure_retains_stage_without_private_detail(self):
        from cdec_control_entry import public_reason
        from subprocess import TimeoutExpired

        def read():
            raise TimeoutExpired("private command", 20, stderr=b"private response")

        with self.assertRaises(TimeoutExpired) as failure:
            jobs.recovery_step("original-decision", jobs.recovery_step, "original-log-download", read)
        self.assertEqual(public_reason(failure.exception),
                         "stage=original-log-download category=subprocess-timeout")

    def test_diagnostics_disclose_only_known_stages_and_numeric_status(self):
        from cdec_control_entry import public_reason

        for stage, status, expected in (
            ("receipt-download", 403, "stage=receipt-download category=predicate cli_http=403"),
            ("receipt-download", "403 private", "stage=receipt-download category=predicate"),
            ("private-stage", 403, "Unclassified controller failure"),
        ):
            with self.subTest(stage=stage, status=status):
                error = Hold("private message")
                error._cdec_recovery_stage = stage
                error._cdec_cli_status = status
                self.assertEqual(public_reason(error), expected)

    def test_write_response_lost_and_transient_readback(self):
        from cdec_record import GitRecord
        from cdec_backoff import Hold
        parent, child, tree = ("1"*40, "2"*40, "3"*40)
        def api(method, path, body):
            if path == "git/trees":
                return {"sha": tree}
            if path == "git/commits":
                return {"sha": child, "tree": {"sha": tree}, "parents": [{"sha": parent}]}
            self.assertEqual((method, path, body), ("PATCH", "git/refs/heads/ops/cdec-backoff",
                                                   {"sha": child, "force": False}))
            raise OSError("lost reply")
        record = GitRecord(Mock(side_effect=api))
        with patch.object(record, "_read_tip", side_effect=[
                Hold("Control API response unavailable"), (child, {"parents": [{"sha": parent}]}, CLEAR)]):
            self.assertEqual(record.replace(parent, CLEAR), child)
        self.assertEqual(len([c for c in record.api.call_args_list if c.args[0] == "PATCH"]), 1)

    def test_claim_requires_exact_child_and_distinguishes_direct_competition(self):
        from cdec_control_entry import public_reason
        from cdec_record import GitRecord

        parent, child, sibling, tree = (s * 40 for s in "1234")
        owner = dict(feed="reservoir", run=9, attempt=1, job=10, source="a"*40)
        request = dict(CLEAR, state="owned", owner=owner)
        peer = dict(request, owner=dict(owner, feed="swe", run=11, job=12))
        unknown = "CDEC claim unconfirmed"
        for rev, base, actual, refusal in (
                (child, parent, request, None),
                (sibling, parent, peer, "Competing CDEC claim on same parent"),
                (sibling, child, peer, unknown),
                (parent, sibling, CLEAR, unknown),
                (child, sibling, request, unknown),
                (child, parent, peer, unknown),
                (sibling, parent, dict(request, owner=dict(owner, source="b"*40)), unknown),
                (sibling, parent, request, unknown)):
            for response in ({"object": {"sha": child}}, OSError("lost response")):
                with self.subTest(rev=rev, base=base, refusal=refusal, lost=isinstance(response, OSError)):
                    api = Mock(side_effect=[{"sha": tree}, {"sha": child, "tree": {"sha": tree},
                                            "parents": [{"sha": parent}]}, response])
                    store = GitRecord(api)
                    observed = {"parents": [{"sha": base}]}
                    with patch.object(store, "_read_tip", return_value=(rev, observed, actual)):
                        if refusal is None:
                            self.assertEqual(store.replace(parent, request), child)
                        else:
                            with self.assertRaises(Hold) as caught:
                                store.replace(parent, request)
                            self.assertEqual(public_reason(caught.exception), refusal)
                    self.assertEqual(api.call_count, 3)
                    api.assert_called_with("PATCH", "git/refs/heads/ops/cdec-backoff",
                                           {"sha": child, "force": False})

    def test_unavailable_output_does_not_claim_success(self):
        with patch.dict(os.environ, GITHUB_OUTPUT="/dev/null/unavailable"):
            with self.assertRaisesRegex(Hold, "Recovery output unavailable"):
                jobs.output("recovered", "a"*40)

    def test_completion_client_forbids_writes(self):
        from cdec_record import LiveAPI
        api = LiveAPI.__new__(LiveAPI)
        api.writer = False
        api.recovery_reader = True
        for method, path in (("POST", "git/commits"), ("PATCH", "git/refs/heads/ops/cdec-backoff")):
            with self.subTest(method=method), self.assertRaisesRegex(Hold, "Read-only collector"):
                api(method, path, {})

    def test_original_decision_and_prepared_child(self):
        from datetime import datetime, timezone
        ts = "2026-01-01T00:01:00Z"
        expiry = str(int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())+120)
        parent, ticket, source, child = (k*40 for k in "1234")
        fields = ["complete-cdec", "5"*40, "10", "91", expiry, parent, ticket,
                  "11", "22", source, "33", "a"*64, "b"*64, child, "99", "111", ""]
        prior = dict(id=99, repository=dict(id=jobs.REPO_ID), head_repository=dict(id=jobs.REPO_ID),
                     workflow_id=jobs.RECOVERY_ID, path=jobs.RECOVERY_WORKFLOW, head_branch="main",
                     event="workflow_dispatch", run_attempt=1, status="completed", conclusion="failure",
                     run_number=90, head_sha=source, actor=dict(id=10), triggering_actor=dict(id=10),created_at=ts)
        job = dict(id=111, run_id=99, name="control", run_attempt=1, head_sha=source, status="completed",
                   conclusion="failure", started_at=ts, completed_at=ts)
        old = ["resolve-cdec", source, "10", "90", expiry, *fields[5:13]]
        intent = dict(parent=parent, child=child, record_sha256=hashlib.sha256(encode(CLEAR)).hexdigest())
        raw = (ts+"   SWE_RECOVERY: "+"/".join(old)+"\n"+ts+" CDEC prepared "+json.dumps(intent)+"\n").encode()
        fields[-1] = hashlib.sha256(raw).hexdigest()
        commit = dict(parents=[dict(sha=parent)],message="Recover CDEC 99 "+"e"*32)
        def get(method, path):
            self.assertEqual(method,"GET")
            if path == "actions/runs/99/attempts/1":
                return prior
            self.assertEqual(path,"actions/runs/99/attempts/1/jobs?per_page=100")
            return dict(total_count=1,jobs=[job])
        store = Mock(api=get)
        store.read_commit.return_value = commit, CLEAR
        with patch.object(jobs,"recovery_job_log",return_value=raw), patch.object(jobs,"reviewed_terminal_source",return_value=True):
            self.assertEqual(jobs.interrupted_decision(store,fields,dict(run_number=91)),source)
            for i,value in ((2,"88"),(5,ticket),(8,"44"),(11,"e"*64),(15,"11"),(16,"a"*64)):
                modified = fields.copy()
                modified[i] = value
                with self.subTest(i=i), self.assertRaises(Hold):
                    jobs.interrupted_decision(store,modified,dict(run_number=91))
            with patch.dict(commit, parents=[dict(sha=ticket)]), self.assertRaisesRegex(Hold,"Wrong interrupted child"):
                jobs.interrupted_decision(store,fields,dict(run_number=91))
            with patch.object(jobs,"reviewed_terminal_source",return_value=False), self.assertRaisesRegex(Hold,"source"):
                jobs.interrupted_decision(store,fields,dict(run_number=91))
        store.replace.assert_not_called()


if __name__ == "__main__":
    unittest.main()
