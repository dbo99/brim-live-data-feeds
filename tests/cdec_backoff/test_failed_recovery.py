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
            if version in jobs.TERMINAL_RELEASES and version != jobs.PR124_SOURCE:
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
