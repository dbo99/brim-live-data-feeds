"""Verify retained SWE410 lineage and refusal of the spent write instruction."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import cdec_live_jobs as jobs
from cdec_backoff import CLEAR, Hold
from cdec_record import LiveAPI


class HistoricalRelease(unittest.TestCase):
    def test_original_release_requires_exact_owner_and_lineage(self):
        child = "b" * 40
        parent = {"parents": [{"sha": "2d9c99263f736da83a27041b625b329e2451228b"}]}
        owner = dict(state="owned", scope=CLEAR["scope"], owner=jobs.SWE410_OWNER.copy())
        rows = {child: ({"parents": [{"sha": jobs.SWE410_TICKET}]}, CLEAR),
                jobs.SWE410_TICKET: (parent, owner)}
        store = Mock()
        store.read_commit.side_effect = rows.__getitem__
        jobs.incident_release(store, child)
        for record, change in [(owner, {"owner": dict(jobs.SWE410_OWNER, job=1)}),
                               (parent, {"parents": []})]:
            with patch.dict(record, change), self.assertRaises(Hold):
                jobs.incident_release(store, child)

    def test_retired_instruction_cannot_enter_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "event.json"
            path.write_text(json.dumps({"inputs": {"swe410_decision": "obsolete"}}))
            with patch.object(jobs, "writer_store") as writer, self.assertRaises(Hold):
                jobs.control(dict(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_EVENT_PATH=str(path),
                                  SWE410_APPLY="obsolete"))
            writer.assert_not_called()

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
