"""Focused provider-free checks for component closure, restricted custody and exact publication."""
from contextlib import redirect_stderr
import copy
import hashlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cdec_live_jobs as jobs
from cdec_backoff import CLEAR, Hold
from cdec_live import CollectorRecord, can_claim, component_receipt, public_state
from cdec_record import encode
from cdec_session import Session


class ComponentAccounting(unittest.TestCase):
    owner = dict(feed="swe", source="a"*40, run=41, attempt=1, job=19)
    ticket = "b"*40

    def setUp(self):
        self.rows = [["NRCS", 31, 200, "ok", "none", True],
                     ["CDEC", -1, 0, "transport_error", "unknown", False]]
        self.receipt = dict(version=2, owner=self.owner, ticket=self.ticket,
                            transfers=self.rows, products=["a"*64]*4)

    def test_unknown_is_charged_and_remains_origin_wide(self):
        self.assertEqual(component_receipt(self.receipt, self.owner, self.ticket),
                         ({"NRCS":1,"CDEC":1}, 31, 4194335))
        state = dict(CLEAR, state="unresolved", owner=self.owner, ticket=self.ticket,
                     spent_sha256=hashlib.sha256(encode(self.receipt)).hexdigest(),
                     component=dict(controller=81, artifact=91, receipt=self.receipt))
        self.assertEqual(public_state(state), state)
        with self.assertRaises(Hold):
            can_claim(state, 100000)
        changed = copy.deepcopy(state)
        changed["component"]["receipt"]["products"][0] = "0"*64
        with self.assertRaises(Hold):
            public_state(changed)

    def test_reservoir_begin_reports_only_valid_unresolved_accounting(self):
        state = dict(CLEAR, state="unresolved", owner=self.owner, ticket=self.ticket,
                     spent_sha256=hashlib.sha256(encode(self.receipt)).hexdigest(),
                     component=dict(controller=81, artifact=91, receipt=self.receipt))
        hold = dict(CLEAR, state="hold", owner=self.owner, route="/dynamicapp/req/JSONDataServlet",
                    http_status=429, observed=100, until=300, redirected=False)
        owner = dict(self.owner, feed="reservoir", run=42, job=20)
        for prior, expected in (
            (state, "CDEC claim blocked before transfer by unresolved accounting\n"),
            (dict(state, spent_sha256="0"*64), ""),
            (hold, ""),
        ):
            with self.subTest(state=prior["state"]), redirect_stderr(io.StringIO()) as err:
                reader, demand, terminal = Mock(), Mock(), Mock()
                reader.read.return_value = ("d"*40, prior)
                store = CollectorRecord(reader, owner, demand, terminal, Mock(), utc=lambda: 200)
                session = Session(store, owner)
                self.assertEqual(session.message(b'{"op":"begin","route":"/dynamicapp/getAll"}'), b"HOLD\n")
                self.assertTrue(session.failed and session.closed)
                self.assertIsNone(session.ticket)
                demand.assert_not_called()
                terminal.assert_not_called()
                self.assertEqual(err.getvalue(), expected)

    def test_independent_nrcs_evidence_and_complete_order(self):
        for rows in ([self.rows[-1]], self.rows[::-1], self.rows + [self.rows[0]],
                     [self.rows[0], ["CDEC",-1,0,"no_measurement","unknown",False]],
                     [self.rows[0], ["NRCS",-1,0,"transport_error","unknown",False], self.rows[-1]],
                     [self.rows[0], ["NRCS",0,429,"ok","indefinite",True], self.rows[-1]],
                     [self.rows[0], ["CDEC",1,302,"ok","none",True], self.rows[-1]]):
            with self.subTest(rows=rows), self.assertRaises(Hold):
                component_receipt(dict(self.receipt, transfers=rows), self.owner, self.ticket)

    def test_replayed_owner_or_unreviewed_payload_refuses(self):
        for change in (dict(run=42),dict(job=20),dict(source="c"*40),dict(attempt=2)):
            with self.subTest(change=change), self.assertRaises(Hold):
                component_receipt(self.receipt,dict(self.owner,**change),self.ticket)
        for change in (dict(ticket="d"*40),dict(products=["f"*64]),dict(owner=dict(self.owner, attempt=True)),dict(raw_headers="untrusted")):
            with self.subTest(change=change), self.assertRaises(Hold):
                component_receipt(dict(self.receipt, **change), self.owner, self.ticket)

    def test_unknown_measurement_seals_the_actual_session(self):
        for operation in (dict(op="response",status=200,retry_after=[]),dict(op="finish"),
                          dict(op="reserve",provider="CDEC"),dict(op="no_connection")):
            store = Mock()
            session = Session(store,self.owner)
            session.ticket = self.ticket
            session.pending = ("/dynamicapp/req/JSONDataServlet", None)
            session.handle(dict(op="reserve",provider="CDEC"))
            session.handle(dict(op="measurement",size=-1,code=0,kind="transport_error",
                                complete_headers=False,retry=[]))
            with self.subTest(op=operation), self.assertRaises(Hold):
                session.handle(operation)
            self.assertEqual(session.spend, [self.rows[-1]])
            store.replace.assert_not_called()

    def test_legacy_graph_cannot_mint_component_marker(self):
        steps = [dict(name=name, number=i+1, status="completed", conclusion="success")
                 for i,name in enumerate((*jobs.SWE_BEFORE_BUILD, jobs.BUILD["swe"],
                                          "CDEC terminal component "+self.ticket+" "+"e"*64))]
        self.assertEqual(jobs.component_marker(dict(steps=steps)), (self.ticket,"e"*64))
        for bad in (steps[1:], steps + [steps[-1]], steps[:-2]+[dict(steps[-2],conclusion="failure"),steps[-1]]):
            with self.assertRaises(Hold):
                jobs.component_marker(dict(steps=bad))
