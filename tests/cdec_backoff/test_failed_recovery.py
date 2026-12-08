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
            return {path: (jobs.PR102_SOURCE if path in changed else release)
                    if revision == historical else revision for path in subset}

        with patch.object(jobs, "source_identity", side_effect=identity):
            self.assertTrue(jobs.reviewed_terminal_source(None, historical, current, paths))
            with self.assertRaisesRegex(Hold, "Invalid Git identity"):
                jobs.reviewed_terminal_source(None, "unknown", "unknown", paths)
            for path in (*gate.SOURCE, *paths):
                with self.subTest(path=path):
                    changed.add(path)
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
            with self.subTest(option=option), patch.dict(os.environ, SWE_CLEARANCE="standing/test"+option), \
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
        base = "standing/eligible"
        option = "nrcs="+"a"*64
        self.assertEqual(gate.standing_bindings(base+";"+option), (base,{option}))
        for raw in (base+";"+option+";"+option, base+";cdec="+"a"*64, "schedule/...;"+option):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                gate.standing_bindings(raw)


if __name__ == "__main__":
    unittest.main()
