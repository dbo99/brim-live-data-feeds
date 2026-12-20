"""Pages v1 integration with synthetic science inputs and disposable local Git remotes."""
import copy
import csv
from contextlib import chdir
from datetime import date
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_main_publisher as shared
from test_phase2_product_publishers import write_scan_product
from test_snow_pillow_publisher import provider_state, write_product

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import main_publisher as main
import scan_operational_guard as guard
import snow_pillow_daily_gate as gate
import pages_release_record as pages
import scan_soil_moisture_publisher as scan
import snow_pillow_publisher as snow


def scan_data(root, hour, cutoff="2026-08-17"):
    write_scan_product(root, f"2026-08-18T{hour:02d}:00:00Z")
    for name in (scan.SUMMARY_PATH, scan.TRACE_SUMMARY_PATH):
        path = root / name
        path.write_text(json.dumps(dict(json.loads(path.read_bytes()), source_cutoff_date=cutoff)))


def swe_data(root, *, partial=False):
    states = {
        "cdec_snow_sensor": provider_state("2025-10-03", "2026-08-18 02:00 AM PDT", 7),
        "nrcs_snotel": provider_state("2025-10-02", "2026-08-18 01:00 AM PDT", 0),
    }
    if partial:
        states = {
            "cdec_snow_sensor": provider_state("2025-10-02", "2026-08-18 01:00 AM PDT", 1),
            "nrcs_snotel": provider_state("2025-10-04", "2026-08-18 03:00 AM PDT", 12),
        }
    write_product(root, states, actions={"nrcs_snotel": "refreshed",
                  "cdec_snow_sensor": "carried_forward" if partial else "refreshed"})


class WorkflowRouting(unittest.TestCase):
    @staticmethod
    def evaluate(expression, context):
        # Evaluate only the simple job predicates from the two reviewed workflows.
        code = " ".join(expression.removeprefix("${{").removesuffix("}}").split())
        code = re.sub(r"\b(?:inputs|github|needs|vars)\.[\w.-]+", lambda m: repr(context[m[0]]), code)
        code = code.replace("!cancelled()", "True").replace("&&", " and ").replace("||", " or ")
        return bool(eval(code, {"__builtins__": {}, "true": True, "startsWith": str.startswith}))

    def test_explicit_certification_or_ordinary_refresh(self):
        for product in (scan, snow):
            workflow = ROOT / ".github/workflows" / f"build-{product.PRODUCT_ID}.yml"
            spec = json.loads(subprocess.check_output(["ruby", "-ryaml", "-rjson", "-e",
                              "puts JSON.generate(YAML.load_file(ARGV[0]))", str(workflow)]))
            dispatch = (spec.get("on") or spec["true"])["workflow_dispatch"]["inputs"]
            self.assertEqual(dispatch["release_mode"]["default"], "refresh")
            self.assertEqual(dispatch["certification_approval"]["default"], "")
            prepare = spec["jobs"]["prepare-candidate"]
            publish = spec["jobs"]["publish-to-main"]
            context = {
                "github.ref": "refs/heads/main", "github.actor": "owner", "github.repository_owner": "owner",
                "github.run_attempt": "1", "github.event_name": "workflow_dispatch", "github.event.schedule": "",
                "inputs.release_mode": "certify-existing", "inputs.certification_approval": "inventory",
                "inputs.acquire_only": False, "inputs.source_cutoff_date": "",
                "inputs.swe_slot": "", "vars.SWE_PROVIDER_CLEARANCE": "slots-v1/example", "needs.prepare-candidate.result": "skipped",
                "needs.prepare-candidate.outputs.no_work": "", "needs.prepare-candidate.outputs.decision": "acquire",
            }
            self.assertFalse(self.evaluate(prepare["if"], context))
            self.assertTrue(self.evaluate(publish["if"], context))
            enabled = [s for s in publish["steps"] if "if" not in s or self.evaluate(s["if"], context)]
            self.assertEqual(len(enabled), 3)
            self.assertIn("steps.final_product.outputs.pages_check", enabled[2]["name"])
            self.assertEqual(enabled[1]["id"], "final_product")
            self.assertEqual(enabled[2]["run"], 'test -n "$PAGES_CHECK"')
            self.assertTrue(enabled[0]["uses"].startswith("actions/checkout@"))
            self.assertIn("exec python3 -B scripts/main_publisher.py certify-existing", enabled[1]["run"])
            subprocess.run(["bash", "-n"], input=enabled[1]["run"], text=True, check=True)
            for name, value in (("github.actor", "other"), ("github.ref", "refs/heads/topic"),
                                ("github.run_attempt", "2"), ("github.event_name", "schedule"),
                                ("inputs.certification_approval", ""), ("needs.prepare-candidate.result", "failure")):
                self.assertFalse(self.evaluate(publish["if"], {**context, name: value}))
            for event, mode in (("schedule", ""), ("workflow_dispatch", "refresh")):
                ordinary = {**context, "github.event_name": event, "inputs.release_mode": mode,
                            "inputs.certification_approval": ""}
                self.assertTrue(self.evaluate(prepare["if"], ordinary))
                self.assertFalse(self.evaluate(publish["if"], ordinary))
                ordinary["needs.prepare-candidate.result"] = "success"
                self.assertTrue(self.evaluate(publish["if"], ordinary))


class PagesTransaction(unittest.TestCase):
    def setUp(self):
        f = self.f = shared.MainPublisherTests()
        f.setUp()
        self.addCleanup(f.tearDown)
        self.repo = f.runner
        self.script = self.repo / "scripts/main_publisher.py"
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "publisher@example.invalid")
        self.legacy_source = self.git("rev-parse", "HEAD")
        scan_data(self.repo, 12)
        self.git("add", "docs/data")
        shared.run(["git", "commit", "-m", guard.SUBJECT], cwd=self.repo,
                   env=dict(os.environ, GIT_COMMITTER_DATE="2026-08-18T18:20:00Z"))
        self.legacy = self.git("rev-parse", "HEAD")
        for module in (main, pages, scan, snow, guard, gate):
            shutil.copyfile(module.__file__, self.repo / "scripts" / Path(module.__file__).name)
        swe_data(self.repo)
        self.git("add", "scripts", "docs/data")
        self.git("commit", "-m", "Accepted synthetic core products")
        self.git("push", "origin", "main")
        self.source = self.git("rev-parse", "HEAD")
        self.env = f.publisher_environment(GITHUB_SHA=self.source, GITHUB_RUN_ID="1234",
                                           GITHUB_RUN_ATTEMPT="1", PYTHONDONTWRITEBYTECODE="1")

    def git(self, *args):
        return shared.run(["git", *args], cwd=self.repo).stdout.strip()

    def cli(self, *args, env=None, ok=True):
        result = shared.run([sys.executable, "-B", str(self.script), *args], cwd=self.repo,
                            env=env or self.env, check=False)
        self.assertEqual(result.returncode == 0, ok, result.stderr + result.stdout)
        return result.stdout

    def ordinary(self, product, *, env=None, ok=True, record=None, subject="New data"):
        names = [arg for p in product.ALLOWLIST for arg in ("--allowlist", str(p))]
        common = ["--product-id", product.PRODUCT_ID, "--candidate-root", str(self.f.candidate), *names]
        if product is scan:
            kind, value = "feed_build_time_utc", scan.validate_product(self.f.candidate)[0]
        else:
            kind, value = "snow_provider_state_v1", snow.semantic_key(snow.validate_product(self.f.candidate))
        self.cli("prepare", *common, "--source-event-sha", self.source, "--output", str(self.f.metadata),
                 "--semantic-key-type", kind, "--semantic-key", value)
        self.assertEqual(len(json.loads(self.f.metadata.read_bytes())["files"]), len(product.ALLOWLIST))
        callback = "scripts/" + Path(product.__file__).name
        return self.cli("publish", *common, "--metadata", str(self.f.metadata), "--commit-subject", subject,
                        "--candidate-validator", callback, "--reconcile-callback", callback,
                        "--staged-validator", callback, "--release-record",
                        record or pages.PRODUCTS[product.PRODUCT_ID][1], env=env, ok=ok)

    def approve(self, product, **changes):
        return dict(dict(product_id=product.PRODUCT_ID, certified_data_sha=self.source,
                         release_source_sha=self.source, files=pages.inventory(product, self.repo)), **changes)

    def certify(self, product, *, approval=None, mode="certify-existing", env=None, ok=True):
        event = self.f.root / "event.json"
        repository = "dbo99/brim-live-data-feeds"
        inputs = dict(release_mode=mode, certification_approval=json.dumps(
            self.approve(product) if approval is None else approval))
        event.write_text(json.dumps(dict(repository=dict(full_name=repository), sender=dict(login="dbo99"),
                                         inputs=inputs)))
        self.output = self.f.root / "job-output"
        context = dict(self.env, GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_EVENT_PATH=str(event),
                       GITHUB_OUTPUT=str(self.output), GITHUB_WORKFLOW_SHA=self.source,
                       GITHUB_REPOSITORY=repository, GITHUB_ACTOR="dbo99", GITHUB_TRIGGERING_ACTOR="dbo99",
                       GITHUB_JOB="publish-to-main", GITHUB_WORKFLOW_REF=(
                           f"{repository}/.github/workflows/build-{product.PRODUCT_ID}.yml@refs/heads/main"))
        context.update(env or {})
        return self.cli("certify-existing", "--product-id", product.PRODUCT_ID, "--release-record",
                        pages.PRODUCTS[product.PRODUCT_ID][1], env=context, ok=ok)

    def remote(self, product, *, only_record=False):
        path = pages.PRODUCTS[product.PRODUCT_ID][1]
        r = self.f.remote
        def read(*args):
            return shared.run(["git", *args], cwd=r).stdout.strip()
        changed = set(read("diff", "--name-only", "main^", "main").splitlines())
        self.assertIn(path, changed)
        self.assertLessEqual(changed, {path, *(str(p) for p in product.ALLOWLIST)})
        self.assertEqual(only_record, changed == {path})
        raw = self.f.remote_file(path)
        record = json.loads(raw)
        self.assertEqual(record["provenance"]["transaction_base_sha"], read("rev-parse", "main^"))
        target = self.f.root / "readback"
        for member in product.ALLOWLIST:
            (target / member).parent.mkdir(parents=True, exist_ok=True)
            (target / member).write_bytes(self.f.remote_file(str(member)))
        pages.verify(product, target, raw)
        self.assertEqual(record["files"], pages.inventory(product, target))
        return record

    def test_scan_initial_absence_new_race_then_same_stale(self):
        path = pages.PRODUCTS[scan.PRODUCT_ID][1]
        for hour in (11, 12):
            scan_data(self.f.candidate, hour)
            self.assertIn("no-op", self.ordinary(scan))
            self.assertEqual(self.source, self.f.remote_head())
        scan_data(self.f.candidate, 13)
        self.ordinary(scan, record=pages.PRODUCTS[snow.PRODUCT_ID][1], ok=False)
        self.ordinary(scan, record="docs/data/unrelated.json", ok=False)
        self.ordinary(scan, env=dict(self.env, GITHUB_RUN_ID=""), ok=False)
        race = dict(self.f.install_race_wrapper(1), GITHUB_SHA=self.source, GITHUB_RUN_ID="1234",
                    GITHUB_RUN_ATTEMPT="1")
        self.assertIn("retrying reconciliation exactly once", self.ordinary(scan, env=race))
        result = self.remote(scan)
        self.assertEqual(result["data_time"]["feed_build_time_utc"], "2026-08-18T13:00:00Z")
        self.assertIsNone(result["provider_state"])
        self.assertEqual(len(result["files"]), 5)
        p = result["provenance"]
        self.assertEqual((p["mode"], p["source_event_sha"], p["run_id"], p["run_attempt"]),
                         ("publication", self.source, "1234", 1))
        self.assertNotEqual(p["transaction_base_sha"], self.source)
        self.assertEqual(self.f.remote_file("race-1.txt"), b"race 1\n")
        before = self.f.remote_head(), self.f.remote_file(path)
        for hour in (13, 12):
            scan_data(self.f.candidate, hour)
            self.assertIn("no-op", self.ordinary(scan))
            self.assertEqual(before, (self.f.remote_head(), self.f.remote_file(path)))

    def test_partial_swe_binds_reconciled_bytes_and_state(self):
        swe_data(self.f.candidate, partial=True)
        candidate = pages.inventory(snow, self.f.candidate)
        self.ordinary(snow)
        record = self.remote(snow)
        self.assertNotEqual(record["files"], candidate)
        self.assertEqual(len(record["files"]), 4)
        final = snow.validate_product(self.f.root / "readback")
        self.assertEqual(record["provider_state"], snow.semantic_payload(final))
        self.assertEqual(record["data_time"]["fetch_end_date"], final.summary["fetch_end_date"])
        cdec = record["provider_state"]["providers"]["cdec_snow_sensor"]
        self.assertEqual(cdec["publication_action"], "carried_forward")
        self.assertEqual(cdec["included_state"], snow.validate_product(self.repo).provider_states["cdec_snow_sensor"])
        self.assertEqual(cdec["included_state"]["observation_date"], "2025-10-03")
        self.assertNotEqual(cdec["included_state"]["observation_date"], record["data_time"]["fetch_end_date"])

    def test_swe_assembled_carry_recovery_and_parent_binding(self):
        # Local file-only origin. Feed each committed product back through the R
        # builder, including the combined and staged floors, then all callbacks.
        cdec, nrcs = snow.PROVIDERS
        record_path = pages.PRODUCTS[snow.PRODUCT_ID][1]

        def publish(mode, instant, *, same=False):
            destination = self.f.root / (mode + instant[:10] + instant[11:13]) / "candidate"
            command = ["Rscript", "--vanilla", "tests/snow_pillow_carry_fixture.R",
                       str(destination), instant, mode, str(self.repo)]
            shared.run(command, cwd=ROOT)
            self.f.candidate = destination
            self.f.metadata = destination.parent / "candidate-metadata.json"
            before = self.f.remote_head()
            self.env["GITHUB_RUN_ID"] = str(int(self.env["GITHUB_RUN_ID"]) + 1)
            result = self.ordinary(snow)
            if same:
                self.assertIn("no-op", result)
                self.assertEqual(before, self.f.remote_head())
                return
            record = self.remote(snow)
            self.assertTrue(pages.verify_publication(
                self.f.remote, snow, self.f.remote_head(), self.source,
                int(self.env["GITHUB_RUN_ID"]), 1))
            self.advance()
            final = snow.validate_product(self.repo)
            self.assertEqual(record["provider_state"], snow.semantic_payload(final))
            return final

        original = publish("full", "2025-10-14 08:00:00")
        for mode, day in (("held", "2025-11-04"), ("short", "2025-11-05"), ("invalid", "2025-11-06")):
            partial = publish(mode, day + " 08:00:00")
            self.assertEqual(partial.actions, {cdec: "carried_forward", nrcs: "refreshed"})
            self.assertEqual(partial.provider_features[cdec], original.provider_features[cdec])
            self.assertEqual(partial.provider_trace[cdec], original.provider_trace[cdec])
            self.assertEqual(partial.provider_states[cdec], original.provider_states[cdec])
            self.assertEqual(partial.provider_states[nrcs]["observation_date"], day)
            self.assertEqual(partial.summary["refresh"]["providers"][cdec]["qa_status"],
                             "not_run" if mode == "held" else "failed")
            qa = partial.summary["qa_guardrails"]
            self.assertLess(len(partial.trace_rows), qa["min_snotel_wteq_rows"] + qa["min_cdec_swe_rows"])
            self.assertEqual(qa["min_current_wy_trace_rows"],
                             qa["min_snotel_wteq_rows"] + len(original.provider_trace[cdec]))
            latest = [row["properties"] for row in partial.provider_features[nrcs]]
            self.assertTrue(any(row["latest_swe_in"] == 0 for row in latest))
            self.assertTrue(any(row["latest_swe_in"] is None for row in latest))
            stale = [row for row in latest if row["swe_delta_suppressed_stale_latest"]]
            self.assertTrue(stale)
            self.assertTrue(all(row[f"swe_delta_{n}day_in"] is None
                                for row in stale for n in (1, 2, 3, 7)))

        recovered = publish("recover", "2025-11-06 09:00:00")
        self.assertEqual(recovered.actions[cdec], "refreshed")
        publish("recover", "2025-11-06 10:00:00", same=True)
        corrected = publish("correct", "2025-11-06 11:00:00")
        self.assertNotEqual(corrected.provider_trace[cdec], recovered.provider_trace[cdec])
        self.assertEqual(corrected.provider_states[nrcs], recovered.provider_states[nrcs])

        # The exact Git generation is authoritative even if someone recomputes
        # the entire record over a plausible altered observation.
        wire = (self.repo / record_path).read_bytes()
        with chdir(self.repo):
            args = (self.source, self.source, self.source, date(2025, 11, 7))
            gate.predecessor(*args)
            path = self.repo / snow.TRACE_PATH
            with path.open(newline="") as stream:
                rows = list(csv.reader(stream))
            for field, altered in (("swe_source_label", "Fixture millimetres"),
                                   ("source_element", "SWE_mm"), ("swe_in", "0.75")):
                changed = copy.deepcopy(rows)
                changed[1][rows[0].index(field)] = altered
                with path.open("w", newline="") as stream:
                    csv.writer(stream, lineterminator="\n").writerows(changed)
                if field == "swe_source_label":
                    with self.assertRaisesRegex(snow.ProductError, "CDEC trace-source counts"):
                        pages.verify(snow, self.repo, wire)
                    continue
                with self.assertRaisesRegex(ValueError, "files binding"):
                    pages.verify(snow, self.repo, wire)
                forged = pages.record(snow, self.repo, json.loads(wire)["provenance"])
                pages.verify(snow, self.repo, forged)
                (self.repo / record_path).write_bytes(forged)
                with self.assertRaises(subprocess.CalledProcessError):
                    gate.predecessor(*args)
        self.assertEqual(self.f.remote_file(record_path), wire)

    def test_record_only_and_repeat_both_products(self):
        for product in (scan, snow):
            with self.subTest(product=product.PRODUCT_ID):
                self.certify(product)
                record = self.remote(product, only_record=True)
                p = record["provenance"]
                self.assertEqual((p["mode"], p["certified_data_sha"]), ("certification", self.source))
                self.assertTrue(all(p[k] is None for k in ("run_id", "run_attempt", "source_event_sha")))
                self.assertEqual(record["files"], pages.inventory(product, self.repo))
                self.assertEqual(record["data_time"], product.release_fields(self.repo)[0])
                old = self.f.remote_head()
                self.assertIn("no-op", self.certify(product))
                self.assertEqual(old, self.f.remote_head())
        self.assertFalse(self.f.artifact.exists())

    def test_refuse_unapproved_or_moved_certification(self):
        for env in ({"GITHUB_ACTOR": "peer"}, {"GITHUB_TRIGGERING_ACTOR": "peer"},
                    {"GITHUB_RUN_ATTEMPT": "2"}, {"GITHUB_EVENT_NAME": "schedule"},
                    {"GITHUB_REF": "refs/heads/other"}, {"GITHUB_WORKFLOW_REF": "other"},
                    {"GITHUB_WORKFLOW_SHA": "7"*40}, {"GITHUB_OUTPUT": ""}):
            self.certify(scan, env=env, ok=False)
        self.certify(scan, mode="refresh", ok=False)
        bad = self.approve(scan)
        bad["files"][0]["bytes"] += 1
        for approval in ({}, bad, self.approve(snow), self.approve(scan, certified_data_sha="0"*40),
                         self.approve(scan, release_source_sha="f"*40)):
            self.certify(scan, approval=approval, ok=False)
        self.assertEqual(self.source, self.f.remote_head())
        scan_data(self.f.candidate, 13)
        self.ordinary(scan)
        before = self.f.remote_head()
        self.certify(scan, ok=False)
        self.assertEqual(before, self.f.remote_head())

    def test_bad_existing_record_cannot_be_repaired(self):
        path = pages.PRODUCTS[scan.PRODUCT_ID][1]
        (self.repo / path).write_bytes(b"{}\n")
        self.git("add", path)
        self.git("commit", "-m", "Broken metadata fixture")
        self.git("push", "origin", "main")
        self.env["GITHUB_SHA"] = self.source = self.f.remote_head()
        self.certify(scan, ok=False)
        for hour in (11, 12, 13):
            scan_data(self.f.candidate, hour)
            self.ordinary(scan, ok=False)
        self.assertEqual(self.source, self.f.remote_head())

    def test_canonical_record_and_binding_rejections(self):
        p = pages.provenance(self.source, self.source, self.env)
        wire = pages.record(scan, self.repo, p)
        pages.verify(scan, self.repo, wire, p)
        body = json.loads(wire)
        self.assertEqual(hashlib.sha256(pages.canonical({k: v for k, v in body.items()
                                                     if k != "generation"})).hexdigest(), body["generation"])
        for raw in (wire.rstrip(), wire + b"\n", b"\xef\xbb\xbf" + wire, wire.replace(b":", b": ", 1),
                    b'{"generation":"duplicate",' + wire[1:],
                    pages.canonical(dict(body, generation="0"*64)) + b"\n"):
            with self.assertRaises(ValueError):
                pages.verify(scan, self.repo, raw)
        del body["generation"]
        for field, value in (("path", "../escape"), ("path", body["files"][1]["path"]),
                             ("bytes", True), ("bytes", 1.0), ("bytes", 0), ("bytes", 2**53),
                             ("sha256", "F"*64), ("extra", 1)):
            changed = copy.deepcopy(body)
            changed["files"][0][field] = value
            with self.assertRaises(ValueError):
                pages.encode(scan, changed)
        for files in (body["files"][:-1], body["files"][::-1], body["files"] * 2):
            with self.assertRaises(ValueError):
                pages.encode(scan, dict(body, files=files))
        for change in ({"bytes": body["files"][0]["bytes"] + 1}, {"sha256": "a"*64}):
            changed = copy.deepcopy(body)
            changed["files"][0].update(change)
            with self.assertRaisesRegex(ValueError, "files binding"):
                pages.verify(scan, self.repo, pages.encode(scan, changed))
        for cutoff in ("2026-02-30", "", None):
            with self.assertRaises(ValueError):
                pages.encode(scan, dict(body, data_time=dict(body["data_time"], source_cutoff_date=cutoff)))
        with self.assertRaisesRegex(ValueError, "transaction provenance"):
            pages.verify(scan, self.repo, wire, dict(p, run_attempt=2))

    def test_certification_race_cannot_follow_changed_core(self):
        race = self.f.install_race_wrapper(1, product_version=3)
        wrapper = self.f.root / "wrapper-bin/git"
        wrapper.write_text(wrapper.read_text().replace("docs/data/product.json", str(scan.STYLE_PATH)))
        stdout = self.certify(scan, env=dict(race, GITHUB_SHA=self.source), ok=False)
        self.assertIn("retrying reconciliation exactly once", stdout)
        self.assertEqual(shared.run(["git", "diff", "--name-only", self.source, "main"],
                                   cwd=self.f.remote).stdout.strip(), str(scan.STYLE_PATH))

    def test_invalid_science_and_index_conversion_refuse(self):
        # The approved inventory alone cannot make malformed observations eligible.
        (self.repo / scan.GEOJSON_PATH).write_text("{}")
        self.git("add", str(scan.GEOJSON_PATH))
        self.git("commit", "-m", "Invalid science fixture")
        self.git("push", "origin", "main")
        self.env["GITHUB_SHA"] = self.source = self.f.remote_head()
        self.certify(scan, ok=False)
        self.assertEqual(self.source, self.f.remote_head())
        (self.repo / snow.TRACE_PATH).write_bytes(b"changed")
        with self.assertRaises(main.PublisherError):
            main._verify_index_bytes(self.repo, [str(snow.TRACE_PATH)])

    def run_row(self, product, number, source, day, *, active=False):
        repo = {"id": gate.REPO_ID}
        return dict(id=1200 + number, run_number=number, run_attempt=1, head_sha=source,
                    repository=repo, head_repository=repo, head_branch="main",
                    path=guard.WORKFLOW if product is scan else gate.WORKFLOW,
                    workflow_id=guard.WORKFLOW_ID if product is scan else gate.SWE_ID,
                    actor={"login": "dbo99"}, triggering_actor={"login": "dbo99"},
                    status="in_progress" if active else "completed", conclusion=None if active else "success",
                    event="schedule" if active else "workflow_dispatch",
                    created_at=f"2026-08-{day}T18:00:00Z")

    @staticmethod
    def graph(run, prep_names, pub_names, skipped=()):
        def job(name, names, index):
            return dict(name=name, id=run["id"]*10+index, head_sha=run["head_sha"], run_attempt=1,
                        run_id=run["id"], status="completed", head_branch="main",
                        started_at=run["created_at"][:11]+("18:10:00Z" if index == 2 else "18:00:00Z"),
                        completed_at=run["created_at"][:11]+("18:30:00Z" if index == 2 else "18:05:00Z"),
                        conclusion="success" if names else "skipped",
                        steps=[dict(name=s, status="completed", number=i+1,
                                    conclusion="skipped" if s in skipped else "success")
                               for i,s in enumerate(names)])
        jobs = [job("prepare-candidate", prep_names, 1), job("publish-to-main", pub_names, 2)]
        if run["workflow_id"] == guard.WORKFLOW_ID:
            jobs.append(job("refuse-private-acquisition", (), 3))
        return jobs

    def certification_history(self, product, day=18, start=2, actions=("certified", "matched")):
        rows, jobs = [], {}
        for i, action in enumerate(actions, start):
            run = self.run_row(product, i, self.source, day)
            self.certify(product, env={"GITHUB_RUN_ID": str(run["id"])})
            label = self.output.read_text().splitlines()[-1].removeprefix("pages_check=")
            self.assertTrue(label.startswith("Pages " + action + " "))
            spec = json.loads(subprocess.check_output(["ruby","-ryaml","-rjson","-e",
                       "puts JSON.generate(YAML.load_file(ARGV[0]))", str(ROOT/run["path"])]))
            body = spec["jobs"]["publish-to-main"]["steps"]
            names = ["Set up job"] + [step["name"] for step in body] + ["Post Check out source event", "Complete job"]
            names[-3] = label
            if product is snow:
                names[-4] = "Retain the verified generation for successor admission"
            skipped = [names[j+1] for j,step in enumerate(body) if "!=" in step.get("if","")]
            jobs[run["id"]] = self.graph(run, (), names, skipped)
            rows.append(run)
        return rows, jobs

    def test_scan_legacy_certification_then_standing_successor(self):
        anchor = self.run_row(scan, 1, self.legacy_source, 18)
        certs, jobs = self.certification_history(scan)
        jobs[anchor["id"]] = self.graph(anchor, guard.PREP_STEPS, guard.PUBLISH_STEPS)
        policy = dict(approved=True, schema=guard.STANDING, kind="standing", acquire_only=False,
                      code_sha256=guard.code_pins(ROOT), budgets=guard.BUDGETS,
                      first_day="2026-08-19", reviewed_source=self.source, predecessor_commit=self.legacy,
                      predecessor_source=self.legacy_source, predecessor_run_id=anchor["id"])
        raw = json.dumps(policy)
        digest = hashlib.sha256(raw.encode()).hexdigest()

        def get(path):
            if path == guard.WORKFLOW_STATE:
                return dict(id=guard.WORKFLOW_ID, path=guard.WORKFLOW, state="active")
            if path.endswith("artifacts?per_page=100"):
                return dict(total_count=0, artifacts=[])
            if path.startswith("actions/runs/"):
                return dict(total_count=3, jobs=jobs[int(path.split("/")[2])])
            self.assertTrue(guard.valid_history_endpoint(path, standing=True))
            return dict(total_count=0, workflow_runs=[])

        def admission(prior, current):
            env = dict(GITHUB_ACTIONS="true", GITHUB_REPOSITORY=guard.REPOSITORY, GITHUB_REF="refs/heads/main",
                       GITHUB_REF_TYPE="branch", GITHUB_WORKFLOW_REF=guard.REPOSITORY+"/"+guard.WORKFLOW+"@refs/heads/main",
                       GITHUB_RUN_ATTEMPT="1", GITHUB_EVENT_NAME="schedule", GITHUB_RUN_ID=str(current["id"]),
                       GITHUB_RUN_NUMBER=str(current["run_number"]), GITHUB_SHA=current["head_sha"],
                       SCAN_PROVIDER_HOLD="false", SCAN_ACQUIRE_ONLY="false", SCAN_DAILY_PILOT_JSON=raw,
                       SCAN_SCHEDULE=guard.TRIGGERS[0], SCAN_NRCS_CLEARANCE="schedule/standing/"+digest)
            with patch.object(guard, "github", get), patch.object(guard, "live_main", return_value=current["head_sha"]):
                return guard.admit(policy, env, guard.stamp(current["created_at"]), policy["code_sha256"],
                                   current, prior+[current], root=self.f.remote)
        current = self.run_row(scan, 4, self.f.remote_head(), 19, active=True)
        self.assertEqual(admission([anchor, *certs], current)["predecessor_commit"], self.legacy)
        with patch.dict(certs[0], conclusion="cancelled"), self.assertRaises(guard.Refused):
            admission([anchor, *certs], current)
        self.advance()
        scan_data(self.f.candidate, 14, cutoff="2026-08-18")
        bundle = guard.bundle_digest({"docs/"+f["path"]:f["sha256"] for f in pages.inventory(scan,self.f.candidate)})
        self.env.update(GITHUB_RUN_ID=str(current["id"]), GIT_COMMITTER_DATE="2026-08-19T18:20:00Z")
        self.ordinary(scan, subject=f"{guard.SUBJECT} (run {current['id']}/1) {digest} {self.legacy} {bundle}")
        current.update(status="completed", conclusion="success")
        names = list(guard.PUBLISH_STEPS)
        names.insert(-2, pages.CERT_STEP)
        jobs[current["id"]] = self.graph(current, guard.PREP_STEPS, names, [pages.CERT_STEP])
        successor = self.run_row(scan, 5, self.f.remote_head(), 20, active=True)
        self.assertEqual(admission([current], successor)["predecessor_commit"], self.f.remote_head())
        with patch.dict(successor, created_at="2026-08-19T20:30:00Z"):
            self.assertEqual(admission([current], successor)["status"], "ALREADY_DELIVERED")

    def advance(self):
        # This is the synthetic runner's file-only origin, never the source checkout.
        self.git("fetch", "origin", "main")
        self.git("merge", "--ff-only", "FETCH_HEAD")
        self.source = self.env["GITHUB_SHA"] = self.f.remote_head()

    def test_swe_certification_receipt_next_admission_and_spending(self):
        release = self.source
        anchor = self.run_row(snow, 1, release, 15)
        certs, jobs = self.certification_history(snow)
        authority = f"slots-v1/2026-08-16/{release}/{release}/after-{anchor['id']}"
        current = self.run_row(snow, 4, self.f.remote_head(), 19, active=True)
        history = [current, *reversed(certs), anchor]
        evidence = []
        def get(path):
            if path == f"actions/workflows/{gate.SWE_ID}/runs?per_page=100":
                return dict(total_count=len(history), workflow_runs=history)
            if path.endswith("artifacts?per_page=100"):
                return dict(total_count=len(evidence), artifacts=evidence)
            return dict(total_count=2, jobs=jobs[int(path.split("/")[2])])

        def admission():
            return gate.standing_generation(release, release, anchor["id"], date(2026,8,16),
                                            history[0], get, "start")
        self.advance()
        with chdir(self.repo), patch.dict(os.environ, SWE_CLEARANCE=authority):
            self.assertEqual(admission(), (release, None))
            prep, pub = jobs[certs[-1]["id"]]
            for row, change in ((prep, {"conclusion":"success"}), (pub, {"conclusion":"failure"}),
                                (certs[-1], {"actor":{"login":"other"}}),
                                (pub["steps"][2], {"conclusion":"success"}),
                                (pub["steps"][-3], {"name":pub["steps"][-3]["name"][:-1]+"!"})):
                with patch.dict(row, change), self.assertRaises(ValueError):
                    admission()
            evidence.append({"id":1})
            with self.assertRaises(ValueError):
                admission()
            evidence.clear()
            self.env["GITHUB_RUN_ID"] = str(current["id"])
            swe_data(self.f.candidate, partial=True)
            self.ordinary(snow, subject=f"Update snow pillow SWE latest feed (run {current['id']})")
            receipt = self.f.root / "receipt-output"
            with patch.dict(os.environ, **self.env, SWE_PREDECESSOR_GENERATION=release,
                            SWE_CHECKED_SLOT="2026-08-19-AM", RUNNER_TEMP=str(self.f.root), GITHUB_OUTPUT=str(receipt)):
                gate.main("receipt")
            published = self.f.remote_head()
            self.assertEqual((self.f.root/"swe-generation.txt").read_text().strip(), published)
            current.update(status="completed", conclusion="success")
            names = ["Verify SWE term and predecessor before publication",
                     "Reconcile and publish Snow Pillow candidate onto current main",
                     "Read back the published generation", receipt.read_text().splitlines()[0].split("=",1)[1]]
            jobs[current["id"]] = self.graph(current, gate.CANDIDATE_STEPS, names)
            jobs[current["id"]][0]["steps"][0].update(
                started_at=current["created_at"], completed_at="2026-08-19T18:05:00Z")
            self.advance()
            # Certifying an already published set cannot refund this day's acquisition.
            matches, extra = self.certification_history(snow, day=19, start=5, actions=("matched",))
            jobs.update(extra)
            history[:0] = [self.run_row(snow, 6, published, 19, active=True), *matches]
            self.assertEqual(admission(), (published, "already_delivered"))
            history[0]["created_at"] = "2026-08-20T18:00:00Z"
            self.assertEqual(admission(), (published, None))
            self.assertFalse(gate.predecessor(release, published, published, date(2026,8,20),
                                              requested=date(2026,8,19)))

    def test_successor_rejects_wrong_transaction_or_final_bytes(self):
        for product in (scan, snow):
            with self.subTest(product=product.PRODUCT_ID):
                self.f.candidate = self.f.root / product.PRODUCT_ID / "candidate"
                self.f.metadata = self.f.candidate.parent / "candidate-metadata.json"
                if product is scan:
                    scan_data(self.f.candidate, 13)
                else:
                    swe_data(self.f.candidate, partial=True)
                self.ordinary(product)
                revision = self.f.remote_head()
                def verify(commit, source=self.source, run=1234, attempt=1):
                    return pages.verify_publication(self.f.remote, product, commit, source, run, attempt)
                self.assertTrue(verify(revision))
                for wrong in (dict(run=777), dict(attempt=2), dict(source=self.legacy_source)):
                    with self.assertRaises(ValueError):
                        verify(revision, **wrong)

                # Keep the true parent and introduce one defect per synthetic sibling.
                self.git("fetch", "origin", "main")
                parent = self.git("rev-parse", revision + "^")
                path = pages.PRODUCTS[product.PRODUCT_ID][1]
                wire = self.f.remote_file(path)
                payload = json.loads(wire)
                def sibling(member, raw):
                    env = dict(os.environ, GIT_INDEX_FILE=str(self.f.root / "fixture-index"))
                    def local(*args, body=None):
                        return subprocess.check_output(["git", *args], cwd=self.repo, env=env,
                                                       input=body).decode().strip()
                    local("read-tree", revision)
                    if raw is None:
                        local("update-index", "--force-remove", "--", member)
                    else:
                        blob = local("hash-object", "-w", "--stdin", body=raw)
                        local("update-index", "--add", "--cacheinfo", f"100644,{blob},{member}")
                    return local("commit-tree", local("write-tree"), "-p", parent, "-m", "Fixture")
                other = snow if product is scan else scan
                for member, raw in (("docs/data/extra", b"extra"), (path, wire.rstrip()), (path, None),
                                    (pages.PRODUCTS[other.PRODUCT_ID][1], wire),
                                    (str(product.GEOJSON_PATH), b"{}")):
                    with self.assertRaises((ValueError, product.ProductError)):
                        pages.verify_publication(self.repo, product, sibling(member, raw), self.source, 1234, 1)
                for field, value in (("source_event_sha", "d"*40), ("transaction_base_sha", "e"*40),
                                     ("run_id", "4321"), ("run_attempt", 2)):
                    changed = copy.deepcopy(payload)
                    del changed["generation"]
                    changed["provenance"][field] = value
                    raw = pages.encode(product, changed)
                    with self.assertRaisesRegex(ValueError, "publication provenance"):
                        pages.verify_publication(self.repo, product, sibling(path, raw), self.source, 1234, 1)
                self.advance()

    def test_all_three_reviewed_lock_contracts(self):
        import snotel_first_run as snotel
        from soil_network_workflow import SNOTEL_SOURCES

        self.assertIn("scripts/main_publisher.py", SNOTEL_SOURCES)
        self.assertNotIn(pages.HELPER, SNOTEL_SOURCES)
        self.assertIn(pages.HELPER, guard.CODE_PATHS)
        self.assertIn(pages.HELPER, gate.SOURCE)
        self.assertEqual(gate.QUEUED_WORKFLOWS, snotel.QUEUED_WORKFLOWS)
        trusted = "a"*40
        for workflow, path in gate.QUEUED_WORKFLOWS.items():
            event = dict(self.run_row(scan, 4, self.source, 19), path=path,
                         workflow_id=workflow, status="queued", conclusion=None)
            reviewed = (ROOT / path).read_text()
            self.assertIn("group: nrcs-provider-preparation", reviewed)
            self.assertIn("group: brim-live-main-publish", reviewed)
            for same in (True, False):
                observed = reviewed if same else reviewed.replace("group: nrcs-provider-preparation","group: other")
                def source(spec):
                    return observed if spec == self.source + ":" + path else reviewed
                if workflow != gate.SWE_ID:
                    with patch.object(gate, "git", lambda command, spec: source(spec)):
                        self.assertEqual(gate.queued_under_lock(event, trusted), same)
                if workflow != snotel.OPERATING_WORKFLOW_ID:
                    self.assertEqual(snotel.queued_under_lock(event, source, trusted), same)
                if workflow != guard.WORKFLOW_ID:
                    def get(url):
                        rows = [event] if f"/{workflow}/" in url and url.endswith("status=queued") else []
                        return dict(total_count=len(rows), workflow_runs=rows)
                    with patch.object(guard,"github",get), patch.object(guard,"git_text",
                            lambda root, command, spec: source(spec)):
                        if same:
                            guard.shared_provider_available(self.repo, trusted)
                        else:
                            with self.assertRaises(guard.Refused):
                                guard.shared_provider_available(self.repo, trusted)
