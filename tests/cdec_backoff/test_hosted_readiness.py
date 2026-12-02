"""Network-free regressions for the hosted CDEC proof's startup checks."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from cdec_backoff import Hold
from cdec_control_entry import public_reason
from cdec_live import HISTORY_RULES, REPO, RULE_PATH, verify_rules
from cdec_linux_child import ISOLATION_CHECK, PROBE, child_command, proof_network, sandbox
from cdec_record import REF


class HostedReadiness(unittest.TestCase):
    pin = "2026-12-01T19:49:23.218-08:00"

    def setUp(self):
        self.rule = dict(id=7, source=REPO, source_type="Repository", target="branch", enforcement="active",
                         conditions=dict(ref_name=dict(include=[REF], exclude=[])),
                         updated_at="2026-12-02T03:49:23.218Z", rules=[dict(type=r) for r in HISTORY_RULES])
        self.effective = [dict(type=r, ruleset_id=7, ruleset_source=REPO, ruleset_source_type="Repository")
                          for r in HISTORY_RULES]

    def api(self, method, path):
        self.assertEqual(method, "GET")
        return {"rulesets/7": self.rule, RULE_PATH: self.effective}[path]

    def test_equivalent_zoned_revision(self):
        verify_rules(self.api, 7, self.pin)
        with patch.dict(self.rule, bypass_actors=[]):
            verify_rules(self.api, 7, "2026-12-02T03:49:23.218000+00:00")

    def test_distinct_or_unrepresentable_version_refuses(self):
        for value in ("2026-12-02T03:49:23.218001Z", "2026-12-02T03:49:23.2180001Z",
                      "2026-12-02T03:49:23.218", "2026-12-02T03:49:23.218-00:00",
                      "2026-12-99T03:49:23.218Z", None):
            with self.subTest(value=value), patch.dict(self.rule, updated_at=value), self.assertRaises(Hold):
                verify_rules(self.api, 7, self.pin)

    def test_unprotected_or_different_ref_refuses(self):
        for difference in (dict(conditions=dict(ref_name=dict(include=["refs/heads/main"], exclude=[]))),
                           dict(bypass_actors=[{}]), dict(enforcement="evaluate"), dict(rules=[]), dict(id=8)):
            with self.subTest(difference=difference), patch.dict(self.rule, difference), self.assertRaises(Hold):
                verify_rules(self.api, 7, self.pin)
        self.effective.pop()
        with self.assertRaisesRegex(Hold, "not effective"):
            verify_rules(self.api, 7, self.pin)

    def test_diagnostic_disclosure_is_closed(self):
        for text in ("Control ruleset revision changed", "Invalid ruleset timestamp", "Control API HTTP 403",
                     "Unbound producer workflow or source", "Controller deadline reached"):
            self.assertEqual(public_reason(Hold(text)), text)
        for error in (ValueError("private"), Hold("Control API HTTP 403\nprivate"), Hold(["private"])):
            self.assertEqual(public_reason(error), "Unclassified controller failure")

    def test_actual_probe_rejects_missing_isolation_properties(self):
        # Execute the actual in-child assertions with synthetic Linux procfs values.
        status = "NoNewPrivs:\t1\n" + "".join(f"{k}: 0\n" for k in
                                              ("CapEff", "CapPrm", "CapInh", "CapBnd", "CapAmb"))
        network = "header\nheader\n lo: 0 0\n"
        cases = ({}, {"uid": 0}, {"groups": [42]}, {"status": status.replace("CapBnd: 0", "CapBnd: 1")},
                 {"status": status.replace("NoNewPrivs:\t1", "NoNewPrivs:\t0")},
                 {"net": network + " eth0: 0 0\n"}, {"shared": "pid"}, {"shared": "net"},
                 {"shared": "ipc"}, {"shared": "uts"}, {"visible": "/outside-canary"},
                 {"secret": True})
        for case in cases:
            env = {"CDEC_CANARY_PATH": "/outside-canary", **{"CDEC_PARENT_" + n.upper(): "original"
                   for n in ("pid", "ipc", "uts", "net")}}
            if case.get("secret"):
                env["GH_TOKEN"] = "fixture"
            def proc(path):
                return {"/proc/self/status": case.get("status", status),
                        "/proc/net/dev": case.get("net", network)}[str(path)]
            def readlink(path):
                return Path("original" if path.name == case.get("shared") else "isolated")
            with self.subTest(case=case), patch.dict(os.environ, env, clear=True), \
                 patch("os.geteuid", return_value=case.get("uid", 65534)), \
                 patch("os.getgroups", return_value=case.get("groups", [])), \
                 patch.object(Path, "read_text", proc), patch.object(Path, "readlink", readlink), \
                 patch.object(Path, "exists", lambda path: str(path) == case.get("visible")):
                if case:
                    with self.assertRaises(AssertionError):
                        exec(ISOLATION_CHECK, {})
                else:
                    exec(ISOLATION_CHECK, {})

    def test_probe_and_fixture_share_privilege_drop_and_namespace_checks(self):
        cmd = sandbox(Path("/ipc"))
        values = {}
        with patch.object(Path, "readlink", return_value=Path("test-namespace")):
            proof_network(cmd, values, "/tmp/private-canary")
        cmd = child_command(cmd, values, ["/usr/bin/python3", "-I", "-c", ISOLATION_CHECK])
        self.assertEqual(cmd[:4], ["/usr/bin/sudo", "-n", "--", "/usr/bin/bwrap"])
        for flag in ("--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--clearenv",
                     "--clear-groups", "--no-new-privs", "--bounding-set=-all", "--reuid=65534"):
            self.assertIn(flag, cmd)
        self.assertTrue(PROBE.startswith(ISOLATION_CHECK))
        compile(PROBE, "<fixture>", "exec")


if __name__ == "__main__":
    unittest.main()
