"""Provider-free regression checks for an authenticated hold already in effect."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cdec_live_jobs as jobs
from cdec_backoff import CLEAR, Hold
from cdec_session import Session, spend_totals


class Isolation(unittest.TestCase):
    owner = dict(feed="swe", run=100, attempt=1, job=123, source="1"*40)

    def test_active_hold_excludes_only_cdec(self):
        reader = Mock()
        rev = "2"*40
        state = dict(CLEAR, state="hold", route="/dynamicapp/req/JSONDataServlet",
                     owner=self.owner, observed=100, until=400, redirected=False, http_status=429)
        reader.read.return_value = rev, state
        reader.tip.return_value = rev
        with patch.object(jobs, "authenticator") as auth:
            self.assertEqual(jobs.swe_cdec_activity(reader, {}, 101), "skip")
            auth.return_value.assert_called_once_with(reader, rev, state)
            self.assertEqual(jobs.swe_cdec_activity(reader, {}, 400), "allowed")
            reader.tip.return_value = "3"*40
            with self.assertRaises(Hold):
                jobs.swe_cdec_activity(reader, {}, 101)
            auth.return_value.side_effect = Hold("Unverified source")
            with self.assertRaises(Hold):
                jobs.swe_cdec_activity(reader, {}, 101)

    def test_ownership_and_unknown_measurement_remain_blocking(self):
        reader = Mock()
        reader.read.return_value = ("2"*40, dict(CLEAR, state="owned", owner=self.owner))
        with self.assertRaises(Hold):
            jobs.swe_cdec_activity(reader, {}, 100)
        reader.cdec_excluded = True
        session = Session(reader, self.owner)
        session.handle(dict(op="reserve", provider="NRCS"))
        session.handle(dict(op="measurement", size=12, code=200, kind="ok", complete_headers=True, retry=[]))
        with self.assertRaises(Hold):
            session.handle(dict(op="begin", route="/dynamicapp/req/JSONDataServlet"))
        reader.replace.assert_not_called()
        self.assertEqual(spend_totals(session.spend)[0], dict(NRCS=1, CDEC=0))
        counts, _, charge = spend_totals([["CDEC", -1, 0, "transport_error", "unknown", False]])
        self.assertEqual((counts["CDEC"], charge), (1, 4194304))

    def test_unresolved_child_requires_its_exact_failed_ledger(self):
        tip, ticket = "2"*40, "3"*40
        state = dict(CLEAR, state="unresolved", owner=self.owner, ticket=ticket, spent_sha256="a"*64)
        reader = Mock()
        reader.tip.return_value = tip
        reader.read.return_value = tip, state
        reader.read_commit.side_effect = {tip: (dict(parents=[dict(sha=ticket)]), state),
                                          ticket: ({}, dict(CLEAR, state="owned", owner=self.owner))}.__getitem__
        env = {"CDEC_RULESET_ID":"1", "CDEC_RULESET_VERSION":"2026-12-01T00:00:00Z"}
        with patch.object(jobs, "verify_rules") as rules, patch.object(jobs, "failure_evidence") as validate:
            validate.return_value = state, ()
            self.assertEqual(jobs.swe_cdec_activity(reader, env, 100), "skip")
            validate.assert_called_once_with(reader.api, env, self.owner, ticket)
            rules.assert_called_once()
            validate.return_value = dict(state, spent_sha256="b"*64), ()
            with self.assertRaises(Hold):
                jobs.swe_cdec_activity(reader, env, 100)

    def test_existing_failed_accounting_cannot_attest_successful_partial_run(self):
        run = dict(workflow_id=jobs.WORKFLOW_IDS["swe"], path=jobs.PATHS["swe"],
                   repository={"id":jobs.REPO_ID}, head_repository={"id":jobs.REPO_ID},
                   id=self.owner["run"], head_sha=self.owner["source"], head_branch="main",
                   event="schedule", run_attempt=1, status="completed", conclusion="success")
        with self.assertRaisesRegex(Hold, "Incomplete failed SWE attempt"):
            jobs.failure_evidence(lambda method, path: run, {"GITHUB_SHA":self.owner["source"]},
                                  self.owner, "3"*40)
